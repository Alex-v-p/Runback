import { DestroyRef, Injectable, inject, signal } from '@angular/core';
import { Subscription, timeout } from 'rxjs';

import { ApiClient } from '../api/api-client';
import { ApiError } from '../api/api-error';

/** `failing`: the server answers, but cannot do its work, for example without its database. */
export type ServerReachability = 'checking' | 'reachable' | 'failing' | 'unreachable';

// No answer at all, or a proxy that says the server behind it did not answer.
const UNREACHABLE_STATUSES = new Set([0, 502, 504]);

const CHECK_INTERVAL_MS = 30_000;

// Longer than the API needs to report that its database is gone, shorter than the interval.
const ANSWER_TIMEOUT_MS = 10_000;

@Injectable({ providedIn: 'root' })
export class ServerStatus {
  private readonly api = inject(ApiClient);
  private readonly state = signal<ServerReachability>('checking');
  private pendingCheck?: Subscription;

  private readonly successCount = signal(0);

  readonly reachability = this.state.asReadonly();

  /** Changes after every successful check, also when the server was reachable already. */
  readonly successfulChecks = this.successCount.asReadonly();

  constructor() {
    const timer = setInterval(() => this.check(), CHECK_INTERVAL_MS);

    inject(DestroyRef).onDestroy(() => {
      clearInterval(timer);
      this.pendingCheck?.unsubscribe();
    });
    this.check();
  }

  check(): void {
    // A server that hangs must not collect open requests: a browser allows only a few at a time.
    this.pendingCheck?.unsubscribe();

    this.pendingCheck = this.api
      .get('/health')
      .pipe(timeout(ANSWER_TIMEOUT_MS))
      .subscribe({
        next: () => {
          this.state.set('reachable');
          this.successCount.update((count) => count + 1);
        },
        error: (error: unknown) => this.state.set(isFailing(error) ? 'failing' : 'unreachable'),
      });
  }
}

/** Whether the server itself answered. A timeout is not an `ApiError`. */
function isFailing(error: unknown): boolean {
  return error instanceof ApiError && !UNREACHABLE_STATUSES.has(error.status);
}
