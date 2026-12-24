/** Loading a page or a part of one (rule 381), and keeping it up to date (rule 382). */

import { DestroyRef, Signal, inject, signal, untracked } from '@angular/core';
import { Observable, Subscription } from 'rxjs';

import { SharedLook } from '../refresh/shared-look';
import { ServerStatus } from '../server/server-status';
import { SessionState } from '../session/session-state';
import { ApiError, isNoAnswerStatus } from './api-error';

/**
 * `waiting`: show nothing yet. `shapes`: grey shapes. `slow`: the shapes and "This takes longer
 * than usual." with Try again. `failed`: the error text. `ready`: the content.
 *
 * A look by itself never leaves `failed` for the shapes: the error stays on screen until an answer
 * arrives. Only `reload()`, the owner's Try again, does.
 */
export type LoadPhase = 'waiting' | 'shapes' | 'slow' | 'failed' | 'ready';

export interface Load<Value> {
  readonly phase: Signal<LoadPhase>;

  /** Stays on screen while it is looked up again, also when that fails. */
  readonly value: Signal<Value | undefined>;

  /** Why the last request failed, or `null`. */
  readonly error: Signal<ApiError | null>;

  /** How old what is on screen is. */
  readonly loadedAt: Signal<Date | null>;

  /** Try again. */
  reload(): void;

  /** For another subject, such as another search: forgets what is shown. */
  restart(): void;

  /**
   * After a save of the page itself: an answer that is on its way may be older than the save, so it
   * is dropped and asked for again. Does nothing while nothing is on its way.
   */
  outdate(): void;
}

export interface LoadOptions<Value> {
  /** What to show when a later look brings something else. A list keeps its order here. */
  merge?: (shown: Value, fresh: Value) => Value;

  /** For a part without a Try again of its own: every look tries after any failure. */
  retryFailed?: boolean;
}

export const SHAPES_AFTER_MS = 300;

export const SLOW_AFTER_MS = 10_000;

export const GIVE_UP_AFTER_MS = 60_000;

/** Call in an injection context; starts at once and stops with its component. */
export function createLoad<Value>(
  request: () => Observable<Value>,
  { merge, retryFailed = false }: LoadOptions<Value> = {},
): Load<Value> {
  const serverStatus = inject(ServerStatus);
  const sharedLook = inject(SharedLook);
  const session = inject(SessionState);

  const phase = signal<LoadPhase>('waiting');
  const value = signal<Value | undefined>(undefined);
  const error = signal<ApiError | null>(null);
  const loadedAt = signal<Date | null>(null);

  let pending: Subscription | undefined;
  let timers: ReturnType<typeof setTimeout>[] = [];

  function stop(): void {
    pending?.unsubscribe();
    pending = undefined;
    timers.forEach(clearTimeout);
    timers = [];
  }

  function fail(failure: ApiError): void {
    stop();
    error.set(failure);

    if (value() === undefined) {
      phase.set('failed');
    }

    if (isNoAnswerStatus(failure.status)) {
      serverStatus.check();
    }
  }

  /** Starts over: phases, time limit and request. */
  function start(byOwner: boolean): void {
    stop();

    // A failed part keeps its words and its button while it is looked at by itself.
    const staysFailed = !byOwner && phase() === 'failed';

    if (value() === undefined && !staysFailed) {
      // After Try again the shapes stay; an empty moment would look like a second failure.
      if (phase() === 'slow' || phase() === 'failed') {
        phase.set('shapes');
      } else {
        phase.set('waiting');
        timers.push(setTimeout(() => phase.set('shapes'), SHAPES_AFTER_MS));
      }

      timers.push(setTimeout(() => phase.set('slow'), SLOW_AFTER_MS));
    }

    timers.push(
      setTimeout(
        () => fail(new ApiError(0, 'too_slow', 'Too slow', 'The server did not answer in time.')),
        GIVE_UP_AFTER_MS,
      ),
    );

    send();
  }

  function send(): void {
    const subscription = request().subscribe({
      next: (fresh) => {
        const shown = value();

        stop();
        value.set(shown !== undefined && merge ? merge(shown, fresh) : fresh);
        error.set(null);
        loadedAt.set(new Date());
        phase.set('ready');
      },
      error: (failure: unknown) => {
        if (!(failure instanceof ApiError)) {
          throw failure;
        }

        fail(failure);
      },
    });

    // An answer that came at once has finished already.
    pending = subscription.closed ? undefined : subscription;
  }

  /** A part that failed for another reason waits for Try again. */
  function waitsForOwner(): boolean {
    const failure = error();

    if (retryFailed || phase() !== 'failed' || !failure) {
      return false;
    }

    // What failed for lack of a session is asked for again once there is one.
    const sessionIsBack = failure.status === 401 && !session.signedOut();

    return !isNoAnswerStatus(failure.status) && !sessionIsBack;
  }

  function look(afterChange: boolean): void {
    if (pending) {
      // The answer on its way may be older than the change. Phases and time limit stay.
      if (afterChange) {
        pending.unsubscribe();
        send();
      }
    } else if (!waitsForOwner()) {
      start(false);
    }
  }

  const stopLooking = sharedLook.register(
    (afterChange) => untracked(() => look(afterChange)),
    loadedAt.asReadonly(),
  );

  inject(DestroyRef).onDestroy(() => {
    stopLooking();
    stop();
  });

  // Untracked, so that an effect which restarts a load doesn't come to depend on its state.
  untracked(() => start(false));

  return {
    phase: phase.asReadonly(),
    value: value.asReadonly(),
    error: error.asReadonly(),
    loadedAt: loadedAt.asReadonly(),
    reload: () => untracked(() => start(true)),
    outdate: () =>
      untracked(() => {
        if (pending) {
          pending.unsubscribe();
          send();
        }
      }),
    restart: () =>
      untracked(() => {
        value.set(undefined);
        error.set(null);
        loadedAt.set(null);
        phase.set('waiting');
        start(false);
      }),
  };
}
