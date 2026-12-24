import { DestroyRef, Injectable, computed, inject, signal } from '@angular/core';
import { Subscription, timeout } from 'rxjs';

import { ApiClient } from '../api/api-client';
import { ApiError, isNoAnswerStatus } from '../api/api-error';

/** `failing`: the server answers, but cannot do its work, for example without its database. */
export type ServerReachability = 'checking' | 'reachable' | 'failing' | 'unreachable';

const CHECK_INTERVAL_MS = 30_000;

// While Runback doesn't answer it is tried sooner; the last delay repeats.
const RETRY_DELAYS_MS = [2_000, 5_000, 10_000, 30_000];

// Longer than the API needs to report that its database is gone, shorter than the interval.
const ANSWER_TIMEOUT_MS = 10_000;

@Injectable({ providedIn: 'root' })
export class ServerStatus {
  private readonly api = inject(ApiClient);
  private readonly state = signal<ServerReachability>('checking');
  private pendingCheck?: Subscription;
  private nextCheck?: ReturnType<typeof setTimeout>;
  private failuresInARow = 0;

  private readonly successCount = signal(0);
  private readonly nextTry = signal<Date | null>(null);
  private readonly lastAnswer = signal<Date | null>(null);

  readonly reachability = this.state.asReadonly();

  /** Everything that saves is greyed then, except Sign out, which is tried. */
  readonly isAway = computed(() => this.state() === 'unreachable' || this.state() === 'failing');

  /** Changes after every successful check, also when the server was reachable already. */
  readonly successfulChecks = this.successCount.asReadonly();

  /** When the next try is, while Runback is away. */
  readonly nextTryAt = this.nextTry.asReadonly();

  readonly lastReachedAt = this.lastAnswer.asReadonly();

  constructor() {
    inject(DestroyRef).onDestroy(() => {
      clearTimeout(this.nextCheck);
      this.pendingCheck?.unsubscribe();
    });
    this.tryNow();
  }

  /**
   * After another request failed. Once Runback is known to be away, or while a try runs, this does
   * nothing: only the own tries move the countdown.
   */
  check(): void {
    const isTrying = this.pendingCheck !== undefined && !this.pendingCheck.closed;

    if (!this.isAway() && !isTrying) {
      this.tryNow();
    }
  }

  /** "Try now", and the tries that come by themselves. */
  tryNow(): void {
    clearTimeout(this.nextCheck);

    // No countdown while a try is running.
    this.nextTry.set(null);

    // A server that hangs must not collect open requests: a browser allows only a few at a time.
    this.pendingCheck?.unsubscribe();

    this.pendingCheck = this.api
      .get('/health')
      .pipe(timeout(ANSWER_TIMEOUT_MS))
      .subscribe({
        next: () => {
          this.failuresInARow = 0;
          this.state.set('reachable');
          this.lastAnswer.set(new Date());
          this.successCount.update((count) => count + 1);
          this.checkAfter(CHECK_INTERVAL_MS);
        },
        error: (error: unknown) => {
          const step = Math.min(this.failuresInARow, RETRY_DELAYS_MS.length - 1);
          const delay = RETRY_DELAYS_MS[step];

          this.failuresInARow += 1;
          this.state.set(isFailing(error) ? 'failing' : 'unreachable');
          this.nextTry.set(new Date(Date.now() + delay));
          this.checkAfter(delay);
        },
      });
  }

  private checkAfter(delay: number): void {
    this.nextCheck = setTimeout(() => this.tryNow(), delay);
  }
}

/** Whether the server itself answered. A timeout is not an `ApiError`. */
function isFailing(error: unknown): boolean {
  return error instanceof ApiError && !isNoAnswerStatus(error.status);
}
