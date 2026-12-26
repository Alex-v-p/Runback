import { Injectable, computed, inject, signal } from '@angular/core';
import { Subscription } from 'rxjs';

import { ApiClient } from '../api/api-client';
import { ApiError } from '../api/api-error';
import type { components } from '../api/generated/schema';
import { SessionState } from '../session/session-state';

type AppInfoResponse = components['schemas']['AppInfo'];

@Injectable({ providedIn: 'root' })
export class AppInfo {
  private readonly api = inject(ApiClient);
  private readonly session = inject(SessionState);
  private readonly info = signal<AppInfoResponse | null>(null);
  private request?: Subscription;

  readonly demoMode = computed(() => this.info()?.mode === 'demo');

  /** Needs a session: call again after signing in. */
  load(): void {
    this.request?.unsubscribe();

    this.request = this.api.get<AppInfoResponse>('/app-info').subscribe({
      next: (info) => this.info.set(info),
      error: (error: unknown) => {
        // After any other failure the last answer still holds: the mode of a library never changes.
        if (error instanceof ApiError && error.status === 401) {
          this.info.set(null);
        }
      },
    });
  }

  /** Tries again after a failure. Does nothing while a request is on its way or without a session. */
  loadIfMissing(): void {
    const isLoading = this.request !== undefined && !this.request.closed;

    if (this.info() === null && !isLoading && !this.session.signedOut()) {
      this.load();
    }
  }
}
