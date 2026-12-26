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
import { Observable, timeout } from 'rxjs';

import { ApiClient } from '../../core/api/api-client';
import { ApiError, NO_ANSWER } from '../../core/api/api-error';
import { earlierTryIn, saysNothingOfEarlierTry } from '../../core/api/change';
import type { components } from '../../core/api/generated/schema';
import {
  NUMBER_USED_CODE,
  QUIET_CHANGE,
  REQUEST_NUMBER,
  RESULT_KEPT_FOR_MS,
  newRequestNumber,
} from '../../core/api/request-number';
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
   * Only for a form that saves nothing (Sign in, the check in Account): every value `send` reads.
   * Other values than in a try without an answer are then simply a new request.
   */
  savesNothing?: () => readonly string[];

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

  /** When the form is closed: a form that saves nothing keeps nothing of what was typed. */
  forget(): void;
}

/**
 * The sending of a form before sign-in or in Account: one press at a time and one true outcome.
 * Needs an injection context.
 *
 * Not `createChange`: that sends an unanswered try again as it was, and a password the owner has
 * replaced on screen must never be sent again. Here every press sends what the form says now. After
 * a lost answer it goes under the same number, so the server either does it, gives the kept answer,
 * or says that the number was used for something else: the earlier values were saved.
 */
export function createFormRequest<Result>(
  options: FormRequestOptions<Result>,
): FormRequest<Result> {
  const api = inject(ApiClient);
  const session = inject(SessionState);

  let number = newRequestNumber();

  // The try under `number` that got no answer; `contents` only for a form that saves nothing.
  let open: { since: number; contents: string | null } | null = null;

  // Nobody can say whether an earlier try was saved, and the server can't be asked any more.
  let maybeSaved = false;

  const contentsNow = () => (options.savesNothing ? JSON.stringify(options.savesNothing()) : null);

  const startAnew = () => {
    number = newRequestNumber();
    open = null;
  };

  const sending = signal(false);
  const secondsLeft = signal(0);
  const outcome = signal<FormOutcome<Result> | null>(null);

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
    startAnew();
    maybeSaved = false;

    if (!left) {
      options.empty();
    }

    tell(result);
  };

  /** A pause empties the password, so the try that held it is not to be answered any more. */
  const forgetWhatWasTyped = () => {
    if (options.savesNothing) {
      startAnew();
    }

    options.pause?.started?.();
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
    forgetWhatWasTyped();
    ticking = setInterval(count, 1000);
  };

  const failedWith = (error: unknown, contents: string | null) => {
    if (!(error instanceof ApiError) || error.code === NO_ANSWER) {
      open = { since: open?.since ?? Date.now(), contents };
      release({ kind: 'answerLost', repeatable: true });

      return;
    }

    const { code, status, retryAfterSeconds } = error;
    const earlier = earlierTryIn(error);

    // Setup and reset check the password to answer a repeat, so these come only after a first try
    // that worked. A number used for other values says the same.
    const workedBefore =
      options.answersWithSignIn &&
      (code === NUMBER_USED_CODE ||
        code === 'sign_in_failed' ||
        (status === 429 && retryAfterSeconds !== null));

    if (workedBefore) {
      succeed({ kind: 'savedEarlier' });

      return;
    }

    if (earlier && options.savesNothing) {
      // Nothing was saved by it, so trying again as something new is all there is to do.
      startAnew();
      release({ kind: 'answerLost', repeatable: true });

      return;
    }

    if (earlier?.kind === 'savedWithoutAnswer') {
      succeed({ kind: 'savedEarlier' });

      return;
    }

    if (earlier) {
      // In a session the number also counts as used after signing in again, so it proves nothing.
      startAnew();
      maybeSaved = true;
      release({ kind: 'answerLost', repeatable: false });

      return;
    }

    // An answer about this number says that the open try wasn't saved, while the server still has
    // results of that time. A wrong setup or reset code is such an answer, also as 429.
    const answersForNumber =
      !saysNothingOfEarlierTry(error) || (options.answersWithSignIn === true && status === 429);
    const afterNoAnswer =
      maybeSaved ||
      (open !== null && (!answersForNumber || Date.now() - open.since >= RESULT_KEPT_FOR_MS));

    if (answersForNumber && !afterNoAnswer) {
      open = null;
    }

    if (status === 401 && options.withSession) {
      // The session was marked with its reason before this was heard of.
      const because = session.sessionEnd()?.signed_out_because ?? null;

      release({ kind: 'signedOut', because, afterNoAnswer });

      return;
    }

    if (status === 429 && options.pause) {
      const seconds = retryAfterSeconds;
      const limit = options.pause.limit;

      if (seconds) {
        pause(seconds);
      } else {
        forgetWhatWasTyped();
      }

      release({ kind: 'paused', limit, seconds, afterNoAnswer });

      return;
    }

    release({ kind: 'refused', code, error, afterNoAnswer });
  };

  const send = () => {
    const contents = contentsNow();

    if (open && contents !== open.contents) {
      startAnew();
    }

    // Quiet: a new look at the library has no session before sign-in or after a password change.
    const context = new HttpContext().set(REQUEST_NUMBER, number).set(QUIET_CHANGE, true);

    options.send(context).subscribe({
      next: (result) => succeed({ kind: 'saved', result }),
      error: (error: unknown) => {
        if (!left) {
          failedWith(error, contents);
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
          error: () => release({ kind: 'notReached', afterNoAnswer: open !== null || maybeSaved }),
        });
    },

    clearOutcome: () => outcome.set(null),

    pause,

    ready: () => sending.set(false),

    forget() {
      // The try without an answer holds what was sent, the password too.
      if (options.savesNothing) {
        startAnew();
      }

      outcome.set(null);
    },
  };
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
