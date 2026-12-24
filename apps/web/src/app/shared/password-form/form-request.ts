import { HttpContext } from '@angular/common/http';
import { DestroyRef, Signal, computed, inject, signal } from '@angular/core';
import { Observable, catchError, map, of, timeout } from 'rxjs';

import { ApiClient } from '../../core/api/api-client';
import { ApiError, NO_ANSWER } from '../../core/api/api-error';
import { createChange } from '../../core/api/change';
import type { components } from '../../core/api/generated/schema';
import { formatReference } from '../../core/messages/save-failure';
import type { Report } from '../../core/messages/report';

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

export interface FormRequestOptions<Result> {
  /** Reads the form at that moment. Pass the context on: it carries the request number. */
  send: (context: HttpContext) => Observable<Result>;

  /** What the button reads meanwhile, such as "Signing in…". */
  busy: string;

  /** The line when Runback isn't there, so nothing was sent. */
  unreachable: string;

  /** The line when Runback says it couldn't do it, such as "Your new password wasn’t saved.". */
  failed: string;

  done: (result: Result) => void;

  /** A refusal the form shows itself, at a field or elsewhere: give true. */
  refused?: (error: ApiError) => boolean;

  /** An earlier try worked and the form was changed since: open Sign in and say so. */
  firstTryWorked: () => void;

  /**
   * Setup and reset: the server checks the password to answer a repeat, so "wrong password" or
   * a pause after a lost answer means that the first try had worked.
   */
  answersWithSignIn?: boolean;

  /**
   * For forms with a session: it has ended. Called with what /auth/status says, and whether a try
   * before this one got no answer, which may have been the one that ended it.
   */
  signedOut?: (because: SignedOutReason, afterNoAnswer: boolean) => void;

  /** A 429. `seconds` defaults to the pause for signing in, as /auth/status gives it. */
  pause?: {
    seconds?: (error: ApiError) => Observable<number | null>;
    /** Empty the password that will be typed again. */
    started?: () => void;
    /** Put the cursor in the emptied field. */
    ended?: () => void;
  };
}

export interface FormRequest {
  /** Being sent or paused: the fields are grey. */
  readonly waiting: Signal<boolean>;

  /** For `[busy]` of the button; empty when nothing is being sent. */
  readonly busy: Signal<string>;

  readonly paused: Signal<boolean>;

  /** The time left, such as "4:32"; empty without a pause. */
  readonly pauseLeft: Signal<string>;

  /** For `<app-form-line>` above the button. */
  readonly line: Signal<FormLineContent | null>;

  /** The press of the main button, once every field is right. */
  submit(): void;

  /** A press that found a wrong field sends nothing but still clears the line. */
  clearLine(): void;

  /** A pause that is on already, from `sign_in_pause_seconds` when the page opens. */
  pause(seconds: number): void;
}

/**
 * The sending of a form before sign-in or in Account: one press at a time, the same request number
 * until it worked, and only words that are true after a lost answer. Needs an injection context.
 */
export function createFormRequest<Result>(options: FormRequestOptions<Result>): FormRequest {
  const api = inject(ApiClient);
  const change = createChange(options.send);

  const sending = signal(false);
  const secondsLeft = signal(0);
  const line = signal<FormLineContent | null>(null);

  // A try was sent and nobody knows whether it was saved.
  let unanswered = false;

  let ticking: ReturnType<typeof setInterval> | undefined;
  let left = false;

  inject(DestroyRef).onDestroy(() => {
    // What is under way is not cancelled, but it no longer moves a page the owner has left.
    left = true;
    clearInterval(ticking);
  });

  const paused = computed(() => secondsLeft() > 0);

  const say = (text: string, problem: Report | null = null) => line.set({ text, problem });

  const status = () =>
    api.get<AuthStatus>('/auth/status').pipe(
      timeout(STATUS_TIMEOUT_MS),
      catchError(() => of(null)),
    );

  const pause = (seconds: number) => {
    const end = Date.now() + seconds * 1000;
    const count = () => {
      secondsLeft.set(Math.max(0, Math.ceil((end - Date.now()) / 1000)));

      if (secondsLeft() === 0) {
        clearInterval(ticking);

        // After the fields can be typed in again.
        setTimeout(() => !left && options.pause?.ended?.());
      }
    };

    clearInterval(ticking);
    line.set(null);
    secondsLeft.set(seconds);
    options.pause?.started?.();
    ticking = setInterval(count, 1000);
  };

  const pauseAfter = (error: ApiError) => {
    const seconds =
      options.pause?.seconds?.(error) ??
      status().pipe(map((answer) => answer?.sign_in_pause_seconds ?? null));

    seconds.subscribe((length) => {
      sending.set(false);

      if (left) {
        return;
      }

      if (length) {
        pause(length);
      } else {
        say(FORM_LINES.pausedUntimed);
      }
    });
  };

  const failedWith = (error: unknown) => {
    if (!(error instanceof ApiError)) {
      sending.set(false);
      say(options.failed);

      return;
    }

    // A lost database (503) may have kept the change before it went.
    const noAnswer =
      error.code === NO_ANSWER || error.code === 'request_still_running' || error.status === 503;

    if (noAnswer) {
      unanswered = true;
      sending.set(false);
      say(FORM_LINES.noAnswer);

      return;
    }

    const repeatOfWhatWorked =
      options.answersWithSignIn && unanswered && (error.status === 401 || error.status === 429);

    if (error.code === 'request_number_used' || repeatOfWhatWorked) {
      unanswered = false;
      change.contentsChanged();
      sending.set(false);
      options.firstTryWorked();

      return;
    }

    if (error.code === 'request_result_unknown') {
      unanswered = false;
      change.contentsChanged();
      sending.set(false);
      say(FORM_LINES.unknown);

      return;
    }

    if (error.status === 401 && options.signedOut) {
      // The answer that was lost may have held this: ask before saying why.
      status().subscribe((answer) => {
        sending.set(false);

        if (!left) {
          options.signedOut?.(answer?.signed_out_because ?? null, unanswered);
        }
      });

      return;
    }

    // A pause says nothing about an earlier try.
    if (error.status === 429) {
      pauseAfter(error);

      return;
    }

    sending.set(false);

    if (options.refused?.(error)) {
      unanswered = false;

      return;
    }

    // Runback failed at it now, which leaves open what became of the earlier try.
    if (unanswered && error.status >= 500) {
      say(FORM_LINES.noAnswer);

      return;
    }

    unanswered = false;
    say(options.failed, {
      sentence: options.failed,
      when: new Date(),
      reference: error.correlationId ? formatReference(error.correlationId) : null,
    });
  };

  const send = () => {
    change.run().subscribe({
      next: (result) => {
        unanswered = false;
        sending.set(false);

        if (!left) {
          options.done(result);
        }
      },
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
    pauseLeft: computed(() => (paused() ? formatCountdown(secondsLeft()) : '')),
    line: line.asReadonly(),

    submit() {
      if (sending() || paused()) {
        return;
      }

      line.set(null);
      sending.set(true);

      api
        .get('/health')
        .pipe(timeout(HEALTH_TIMEOUT_MS))
        .subscribe({
          next: () => !left && send(),
          error: () => {
            sending.set(false);
            say(unanswered ? FORM_LINES.awayAfterNoAnswer : options.unreachable);
          },
        });
    },

    clearLine: () => line.set(null),

    pause,
  };
}

/** `4:32` */
function formatCountdown(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}
