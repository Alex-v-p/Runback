import { HttpContext } from '@angular/common/http';
import {
  DestroyRef,
  Signal,
  computed,
  inject,
  linkedSignal,
  signal,
  untracked,
} from '@angular/core';
import { Observable, catchError, map, of, timeout } from 'rxjs';

import { ApiClient } from '../../core/api/api-client';
import { ApiError, NO_ANSWER } from '../../core/api/api-error';
import { createChange } from '../../core/api/change';
import type { components } from '../../core/api/generated/schema';
import { QUIET_CHANGE } from '../../core/api/request-number';
import type { Report } from '../../core/messages/report';
import { formatReference } from '../../core/messages/save-failure';

type AuthStatus = components['schemas']['AuthStatus'];

/** Why the server says this browser is signed out; null when it doesn't know or can't be asked. */
export type SignedOutReason = AuthStatus['signed_out_because'];

// "Runback is there" is asked before anything is sent (board A1).
const HEALTH_TIMEOUT_MS = 2_000;

const STATUS_TIMEOUT_MS = 10_000;

export const FORM_LINES = {
  noAnswer: 'Runback didn’t answer in time. Try again; nothing is done twice.',
  // After a try without an answer "nothing was saved" may be untrue, so nothing is claimed.
  awayAfterNoAnswer: 'Runback can’t be reached. Try again in a moment.',
  // ASSUMPTION(BE1-r8): no board has words for a result the server no longer knows.
  unknown: 'Runback can’t say whether this was saved. Reload the page to see.',
  // ASSUMPTION(A-26): for a pause whose length the page doesn't get.
  pausedUntimed: 'Too many tries. Try again later.',
} as const;

export interface FormLineContent {
  text: string;
  /** For "See details", only when Runback itself failed at something. */
  problem: Report | null;
}

/** Whose tries are paused: they have their own words and their own length. */
export type PauseLimit = 'signIn' | 'passwordChange';

/**
 * What became of a press; every press ends in exactly one. `earlierTryUnknown`: a try before this
 * one got no answer and may have worked, so the page may not say that nothing was saved, nor that
 * somebody else did it.
 */
export type FormOutcome<Result> =
  | { kind: 'saved'; result: Result }
  /** An earlier try worked and its result is gone: open Sign in with "Your first try worked". */
  | { kind: 'savedEarlier' }
  /** Runback answered no. Also a 429 of a form without a pause, such as a wrong setup code. */
  | { kind: 'refused'; code: string; error: ApiError; earlierTryUnknown: boolean }
  | { kind: 'paused'; limit: PauseLimit; seconds: number | null; earlierTryUnknown: boolean }
  /** Sent, and nobody knows whether it was saved. `repeatable`: pressing again can't do it twice. */
  | { kind: 'answerLost'; repeatable: boolean }
  | { kind: 'signedOut'; because: SignedOutReason; earlierTryUnknown: boolean }
  /** Nothing was sent at this press. */
  | { kind: 'notReached'; earlierTryUnknown: boolean };

export interface FormRequestOptions<Result> {
  /** Reads the form at that moment. Pass the context on: it carries the request number. */
  send: (context: HttpContext) => Observable<Result>;

  /** What the button reads meanwhile, such as "Signing in…". */
  busy: string;

  /**
   * Empties every password and code. Called once it is saved, before `tell`. Do nothing only for a
   * check whose next step sends the same values.
   */
  empty: () => void;

  /** The outcome of a press. */
  tell: (outcome: FormOutcome<Result>) => void;

  /**
   * Setup and reset: the server checks the password to answer a repeat, so "wrong password" or
   * its pause after a lost answer means that the first try had worked.
   */
  answersWithSignIn?: boolean;

  /** A form in a session: a 401 means that the sign-in ended. */
  withSession?: boolean;

  /**
   * Only for a form that pauses (Sign in, the current password). Without it a 429 is a refusal and
   * the form is never greyed: setup and reset must always work (rule 398).
   */
  pause?: {
    limit: PauseLimit;
    /** Empty the password that will be typed again. */
    started?: () => void;
    /** Put the cursor in the emptied field. */
    ended?: () => void;
  };
}

export interface FormRequest<Result> {
  /** Being sent, saved and about to be left, or paused: the fields are grey. */
  readonly waiting: Signal<boolean>;

  /** For `[busy]` of the button; empty when nothing is being sent. */
  readonly busy: Signal<string>;

  readonly paused: Signal<boolean>;

  /** The time left, such as "4:32"; empty without a pause. */
  readonly pauseLeft: Signal<string>;

  /** The same, but it changes only once a minute: for a screen reader. */
  readonly pauseSpoken: Signal<string>;

  /** That of the last press; null from the next press on. */
  readonly outcome: Signal<FormOutcome<Result> | null>;

  /** The press of the main button, once every field is right. */
  submit(): void;

  /** A press that found a wrong field sends nothing but still clears the last outcome. */
  clearOutcome(): void;

  /** A pause that is on already, from `sign_in_pause_seconds` when the page opens. */
  pause(seconds: number): void;

  /** After saving, for a form that stays on screen: it can be used again. */
  ready(): void;
}

/**
 * The sending of a form before sign-in or in Account: one press at a time, the same request number
 * until it worked, and one true outcome. Needs an injection context.
 */
export function createFormRequest<Result>(
  options: FormRequestOptions<Result>,
): FormRequest<Result> {
  const api = inject(ApiClient);

  // Quiet: a new look at the library has no session before sign-in, and none after a password change.
  const change = createChange((context) => options.send(context.set(QUIET_CHANGE, true)));

  const sending = signal(false);
  const secondsLeft = signal(0);
  const outcome = signal<FormOutcome<Result> | null>(null);

  // A try was sent and nobody knows whether it was saved. A refusal later doesn't settle that: the
  // server forgets a result after 15 minutes and when it restarts.
  let unanswered = false;

  let ticking: ReturnType<typeof setInterval> | undefined;
  let left = false;

  inject(DestroyRef).onDestroy(() => {
    // What is under way is not cancelled, but it no longer moves a page the owner has left.
    left = true;
    clearInterval(ticking);
  });

  const paused = computed(() => secondsLeft() > 0);

  const pauseLeft = computed(() => (paused() ? formatCountdown(secondsLeft()) : ''));

  const pauseSpoken = linkedSignal({
    // A computed source: only a new minute, not every second, takes a new text.
    source: computed(() => Math.ceil(secondsLeft() / 60)),
    computation: () => untracked(pauseLeft),
  });

  const tell = (result: FormOutcome<Result>) => {
    if (left) {
      return;
    }

    outcome.set(result);
    options.tell(result);
  };

  const release = (result: FormOutcome<Result>) => {
    sending.set(false);
    tell(result);
  };

  /** Stays waiting: the page is about to be left, and a second press would be a new change. */
  const succeed = (result: FormOutcome<Result>) => {
    unanswered = false;

    if (!left) {
      options.empty();
    }

    tell(result);
  };

  const status = () =>
    api.get<AuthStatus>('/auth/status').pipe(
      timeout(STATUS_TIMEOUT_MS),
      catchError(() => of(null)),
    );

  const pause = (seconds: number) => {
    if (!options.pause) {
      return;
    }

    let milliseconds = seconds * 1000;
    let wall = Date.now();
    let steady = performance.now();

    // The clock of the device may be changed, and the steady one may stop while it sleeps: each
    // tick counts the longer of the two, so the time left never goes up.
    const count = () => {
      milliseconds -= Math.max(0, Date.now() - wall, performance.now() - steady);
      wall = Date.now();
      steady = performance.now();
      secondsLeft.set(Math.max(0, Math.ceil(milliseconds / 1000)));

      if (secondsLeft() === 0) {
        clearInterval(ticking);

        // After the fields can be typed in again.
        setTimeout(() => !left && options.pause?.ended?.());
      }
    };

    clearInterval(ticking);
    secondsLeft.set(seconds);
    options.pause.started?.();
    ticking = setInterval(count, 1000);
  };

  const pauseAfter = (error: ApiError, limit: PauseLimit) => {
    // Only the pause for signing in is in the status as well.
    const known = retryAfter(error);
    const length =
      known !== null || limit !== 'signIn'
        ? of(known)
        : status().pipe(map((answer) => answer?.sign_in_pause_seconds ?? null));

    length.subscribe((seconds) => {
      if (left) {
        return;
      }

      sending.set(false);

      if (seconds) {
        pause(seconds);
      } else {
        options.pause?.started?.();
      }

      tell({ kind: 'paused', limit, seconds: seconds || null, earlierTryUnknown: unanswered });
    });
  };

  const lost = () => {
    unanswered = true;
    release({ kind: 'answerLost', repeatable: true });
  };

  const failedWith = (error: unknown) => {
    // A lost database (503) may have kept the change before it went.
    if (
      !(error instanceof ApiError) ||
      error.code === NO_ANSWER ||
      error.code === 'request_still_running' ||
      error.status === 503
    ) {
      lost();

      return;
    }

    // The sign-in limit says how long to wait; a wrong setup or reset code doesn't.
    const repeatOfWhatWorked =
      options.answersWithSignIn &&
      unanswered &&
      (error.status === 401 || (error.status === 429 && retryAfter(error) !== null));

    // ASSUMPTION(step-11): `request_saved` is the code of "saved, but the answer is lost".
    if (
      error.code === 'request_number_used' ||
      error.code === 'request_saved' ||
      repeatOfWhatWorked
    ) {
      change.contentsChanged();
      succeed({ kind: 'savedEarlier' });

      return;
    }

    if (error.code === 'request_result_unknown') {
      // The same number would be answered like this for ever.
      change.contentsChanged();
      unanswered = true;
      release({ kind: 'answerLost', repeatable: false });

      return;
    }

    if (error.status === 401 && options.withSession) {
      // The answer that was lost may have held this: ask before saying why.
      status().subscribe((answer) => {
        const because = answer?.signed_out_because ?? null;

        release({ kind: 'signedOut', because, earlierTryUnknown: unanswered });
      });

      return;
    }

    if (error.status === 429 && options.pause) {
      pauseAfter(error, options.pause.limit);

      return;
    }

    // Runback failed at it now, which leaves open what became of the earlier try.
    if (unanswered && error.status >= 500) {
      lost();

      return;
    }

    release({ kind: 'refused', code: error.code, error, earlierTryUnknown: unanswered });
  };

  const send = () => {
    change.run().subscribe({
      next: (result) => succeed({ kind: 'saved', result }),
      error: (error: unknown) => {
        if (!left) {
          failedWith(error);
        }
      },
    });
  };

  return {
    waiting: computed(() => sending() || paused()),
    busy: computed(() => (sending() ? options.busy : '')),
    paused,
    pauseLeft,
    pauseSpoken: pauseSpoken.asReadonly(),
    outcome: outcome.asReadonly(),

    submit() {
      if (sending() || paused()) {
        return;
      }

      outcome.set(null);
      sending.set(true);

      api
        .get('/health')
        .pipe(timeout(HEALTH_TIMEOUT_MS))
        .subscribe({
          next: () => !left && send(),
          error: () => release({ kind: 'notReached', earlierTryUnknown: unanswered }),
        });
    },

    clearOutcome: () => outcome.set(null),

    pause,

    ready: () => sending.set(false),
  };
}

/** The lines that are the same on every form; null when the page has its own words. */
export function sharedLine<Result>(
  outcome: FormOutcome<Result>,
  /** For example "Runback can’t be reached. Your password wasn’t checked. …". */
  unreachable: string,
): string | null {
  if (outcome.kind === 'answerLost') {
    return outcome.repeatable ? FORM_LINES.noAnswer : FORM_LINES.unknown;
  }

  if (outcome.kind === 'notReached') {
    return outcome.earlierTryUnknown ? FORM_LINES.awayAfterNoAnswer : unreachable;
  }

  return null;
}

/** For "See details" beside a sentence about something Runback failed at. */
export function reportOf(sentence: string, error: ApiError): Report {
  const reference = error.correlationId ? formatReference(error.correlationId) : null;

  return { sentence, when: new Date(), reference };
}

/** The `Retry-After` of the answer, in seconds. */
function retryAfter(error: ApiError): number | null {
  // ASSUMPTION(step-11): D0 adds `ApiError.retryAfterSeconds`; read like this until it is there.
  return (error as ApiError & { retryAfterSeconds?: number | null }).retryAfterSeconds ?? null;
}

/** `4:32` */
function formatCountdown(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}
