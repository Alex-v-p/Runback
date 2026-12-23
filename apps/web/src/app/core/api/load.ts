/** Loading a page or a part of one (rule 381), and keeping it up to date (rule 382). */

import { DestroyRef, Signal, inject, signal } from '@angular/core';
import { Observable, Subscription } from 'rxjs';

import { SharedLook } from '../refresh/shared-look';
import { ServerStatus } from '../server/server-status';
import { ApiError, isNoAnswerStatus } from './api-error';

/**
 * `waiting`: show nothing yet. `shapes`: grey shapes. `slow`: the shapes and "This takes longer
 * than usual." with Try again. `failed`: the error text. `ready`: the content.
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
}

export interface LoadOptions<Value> {
  /** What to show when a later look brings something else. A list keeps its order here. */
  merge?: (shown: Value, fresh: Value) => Value;
}

const SHAPES_AFTER_MS = 300;

const SLOW_AFTER_MS = 10_000;

const GIVE_UP_AFTER_MS = 60_000;

/** Call in an injection context; starts at once and stops with its component. */
export function createLoad<Value>(
  request: () => Observable<Value>,
  { merge }: LoadOptions<Value> = {},
): Load<Value> {
  const serverStatus = inject(ServerStatus);
  const sharedLook = inject(SharedLook);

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

  function start(): void {
    stop();

    const isFirst = value() === undefined;

    if (isFirst) {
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

  function look(): void {
    const failure = error();

    // A part that failed for another reason waits for Try again.
    const waitsForOwner = phase() === 'failed' && failure && !isNoAnswerStatus(failure.status);

    if (!pending && !waitsForOwner) {
      start();
    }
  }

  const stopLooking = sharedLook.register(look);

  inject(DestroyRef).onDestroy(() => {
    stopLooking();
    stop();
  });

  start();

  return {
    phase: phase.asReadonly(),
    value: value.asReadonly(),
    error: error.asReadonly(),
    loadedAt: loadedAt.asReadonly(),
    reload: start,
    restart: () => {
      value.set(undefined);
      error.set(null);
      phase.set('waiting');
      start();
    },
  };
}
