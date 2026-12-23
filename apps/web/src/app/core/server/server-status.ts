import { DestroyRef, Injectable, inject, signal } from '@angular/core';

import { ApiClient } from '../api/api-client';
import { ApiError } from '../api/api-error';

/** `failing`: the server answers, but cannot do its work, for example without its database. */
export type ServerReachability = 'checking' | 'reachable' | 'failing' | 'unreachable';

// No answer at all, or a proxy that says the server behind it did not answer.
const UNREACHABLE_STATUSES = new Set([0, 502, 504]);

const CHECK_INTERVAL_MS = 30_000;

@Injectable({ providedIn: 'root' })
export class ServerStatus {
  private readonly api = inject(ApiClient);
  private readonly state = signal<ServerReachability>('checking');

  readonly reachability = this.state.asReadonly();

  constructor() {
    const timer = setInterval(() => this.check(), CHECK_INTERVAL_MS);

    inject(DestroyRef).onDestroy(() => clearInterval(timer));
    this.check();
  }

  check(): void {
    this.api.get('/health').subscribe({
      next: () => this.state.set('reachable'),
      error: (error: ApiError) =>
        this.state.set(UNREACHABLE_STATUSES.has(error.status) ? 'unreachable' : 'failing'),
    });
  }
}
