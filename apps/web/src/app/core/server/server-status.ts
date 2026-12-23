import { DestroyRef, Injectable, inject, signal } from '@angular/core';

import { ApiClient } from '../api/api-client';

export type ServerReachability = 'checking' | 'reachable' | 'unreachable';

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
      error: () => this.state.set('unreachable'),
    });
  }
}
