import { Injectable, computed, inject, signal } from '@angular/core';

import { ApiClient } from '../api/api-client';

// Mirrors `GET /api/app-info`; switch to the generated type once the contract has it.
export interface AppInfoResponse {
  mode: 'demo' | 'real';
  version: string;
  time_zone: string;
}

@Injectable({ providedIn: 'root' })
export class AppInfo {
  private readonly api = inject(ApiClient);
  private readonly info = signal<AppInfoResponse | null>(null);

  readonly demoMode = computed(() => this.info()?.mode === 'demo');

  /** Needs a session: call again after signing in. */
  load(): void {
    this.api.get<AppInfoResponse>('/app-info').subscribe({
      next: (info) => this.info.set(info),
      // Without an answer the mode is unknown, so no label is shown.
      error: () => this.info.set(null),
    });
  }
}
