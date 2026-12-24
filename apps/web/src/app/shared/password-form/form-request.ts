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
import { Observable, catchError, of, tap, throwError, timeout } from 'rxjs';

import { ApiClient } from '../../core/api/api-client';
import { ApiError, NO_ANSWER } from '../../core/api/api-error';
import { createChange, earlierTryIn } from '../../core/api/change';
import type { components } from '../../core/api/generated/schema';
import { QUIET_CHANGE, SAVED_CODE } from '../../core/api/request-number';
import { ERROR_TEXT } from '../../core/format/errors';
import type { Report } from '../../core/messages/report';
import { formatReference } from '../../core/messages/save-failure';
import { SessionState } from '../../core/session/session-state';

/** Why the server says this browser is signed out; null when it doesn't know or can't be asked. */
export type SignedOutReason = components['schemas']['AuthStatus']['signed_out_because'];

// "Runback is there" is asked before anything is sent (board A1).
const HEALTH_TIMEOUT_MS = 2_000;

export const FORM_LINES = {
  // After a try without an answer "nothing was saved" may be untrue, so nothing is claimed.
  awayAfterNoAnswer: 'Runback can’t be reached. Try again in a moment.',
  // ASSUMPTION(A-26): for a pause whose length the server didn't send.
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
 * What became of a press; every press ends in exactly one. `afterNoAnswer`: a try before this one
 * got no answer and may have worked, so the page may not say that nothing was saved, nor that
 * somebody else did it.
 */
export type FormOutcome<Result> =
  | { kind: 'saved'; result: Result }
  /** An earlier try worked and its result is gone: open Sign in with "Your first try worked". */
  | { kind: 'savedEarlier' }
  /** Runback answered no. Also a 429 of a form without a pause, such as a wrong setup code. */
  | { kind: 'refused'; code: string; error: ApiError; afterNoAnswer: boolean }
  | { kind: 'paused'; limit: PauseLimit; seconds: number | null; afterNoAnswer: boolean }
  /** Sent, and nobody knows whether it was saved. `repeatable`: pressing again can't do it twice. */
  | { kind: 'answerLost'; repeatable: boolean }
  | { kind: 'signedOut'; because: SignedOutReason; afterNoAnswer: boolean }
  /** Nothing was sent at this press. */
  | { kind: 'notReached'; afterNoAnswer: boolean };

export interface FormRequestOptions<Result> {
  /** Reads the form at that moment. Pass the context on: it carries the request number. */
  send: (context: HttpContext) => Observable<Result>;

  /**
   * Every value `send` takes from the form. A press with other values after a lost answer is a
   * change in the form, which `createChange` has its rule for.
   */
  contents: () => readonly string[];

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
 * The sending of a form before sign-in or in Account: one press at a time and one true outcome.
 * Request numbers and tries without an answer are `createChange`'s. Needs an injection context.
 */
export function createFormRequest<Result>(
  options: FormRequestOptions<Result>,
): FormRequest<Result> {
  const api = inject(ApiClient);
  const session = inject(SessionState);

  const contentsNow = () => JSON.stringify(options.contents());

  // What the form held at the last press, and in the request that was answered last.
  let pressedWith: string | null = null;
  let answeredWith: string | null = null;

  // Nobody can say whether an earlier try was saved, and the form was sent on regardless.
  let maybeSaved = false;

  const change = createChange(
    (context) => {
      const sentWith = contentsNow();

      // Quiet: a new look at the library has no session before sign-in or after a password change.
      return options.send(context.set(QUIET_CHANGE, true)).pipe(
        tap(() => (answeredWith = sentWith)),
        catchError((error: unknown) =>
          throwError(() => (options.answersWithSignIn ? ofSetupOrReset(error) : error)),
        ),
      );
    },
    // A password form sent twice makes nothing twice, so an unknown result doesn't lock it: the
    // owner must always be able to get in. What is known to be saved is not sent over.
    (earlier) => {
      maybeSaved ||= earlier.kind === 'unknown';

      return of(earlier.kind === 'unknown');
    },
  );

  const sending = signal(false);
  const secondsLeft = signal(0);
  const outcome = signal<FormOutcome<Result> | null>(null);

  // A try got no answer and nothing has settled it: for the words when Runback is away.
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
    maybeSaved = false;
    pressedWith = null;

    if (!left) {
      options.empty();
    }

    tell(result);
  };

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

  const failedWith = (error: unknown) => {
    if (!(error instanceof ApiError) || error.code === NO_ANSWER) {
      unanswered = true;
      release({ kind: 'answerLost', repeatable: true });

      return;
    }

    const earlier = earlierTryIn(error);

    if (earlier?.kind === 'savedWithoutAnswer') {
      succeed({ kind: 'savedEarlier' });

      return;
    }

    if (earlier) {
      unanswered = true;
      release({ kind: 'answerLost', repeatable: false });

      return;
    }

    const { code, status } = error;
    const afterNoAnswer = error.afterNoAnswer || maybeSaved;

    unanswered = afterNoAnswer;

    if (status === 401 && options.withSession) {
      // The session was marked with its reason before this was heard of.
      const because = session.sessionEnd()?.signed_out_because ?? null;

      release({ kind: 'signedOut', because, afterNoAnswer });

      return;
    }

    if (status === 429 && options.pause) {
      const seconds = error.retryAfterSeconds;
      const limit = options.pause.limit;

      if (seconds) {
        pause(seconds);
      } else {
        options.pause.started?.();
      }

      release({ kind: 'paused', limit, seconds, afterNoAnswer });

      return;
    }

    release({ kind: 'refused', code, error, afterNoAnswer });
  };

  const send = () => {
    change.run().subscribe({
      // The answer may be that of an earlier press, sent again, with what the form held then.
      next: (result) =>
        succeed(
          answeredWith === pressedWith ? { kind: 'saved', result } : { kind: 'savedEarlier' },
        ),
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
          next: () => {
            if (left) {
              return;
            }

            if (pressedWith !== null && pressedWith !== contentsNow()) {
              change.contentsChanged();
            }

            pressedWith = contentsNow();
            send();
          },
          error: () => release({ kind: 'notReached', afterNoAnswer: unanswered }),
        });
    },

    clearOutcome: () => outcome.set(null),

    pause,

    ready: () => sending.set(false),
  };
}

/**
 * Setup and reset check the password to answer a repeat, so "wrong password" or the pause of
 * signing in can only come after a first try that worked. A wrong code is refused with 429 too,
 * without a time: that is an answer about the try, not one that leaves it open.
 */
function ofSetupOrReset(error: unknown): unknown {
  if (!(error instanceof ApiError) || (error.status !== 401 && error.status !== 429)) {
    return error;
  }

  const { code, title, detail, correlationId, retryAfterSeconds } = error;

  if (code === 'sign_in_failed' || retryAfterSeconds !== null) {
    return new ApiError(409, SAVED_CODE, title, detail, correlationId);
  }

  return error.status === 429 ? new ApiError(400, code, title, detail, correlationId) : error;
}

/** The lines that are the same on every form; null when the page has its own words. */
export function sharedLine<Result>(
  outcome: FormOutcome<Result>,
  /** For example "Runback can’t be reached. Your password wasn’t checked. …". */
  unreachable: string,
): string | null {
  if (outcome.kind === 'answerLost') {
    return outcome.repeatable ? ERROR_TEXT.noAnswer : ERROR_TEXT.unknownResult;
  }

  if (outcome.kind === 'notReached') {
    return outcome.afterNoAnswer ? FORM_LINES.awayAfterNoAnswer : unreachable;
  }

  return null;
}

/** For "See details" beside a sentence about something Runback failed at. */
export function reportOf(sentence: string, error: ApiError): Report {
  const reference = error.correlationId ? formatReference(error.correlationId) : null;

  return { sentence, when: new Date(), reference };
}

/** `4:32` */
function formatCountdown(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}
