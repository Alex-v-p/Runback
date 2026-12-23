import { Injectable, inject } from '@angular/core';
import { Router } from '@angular/router';

import { addresses } from '../addresses/addresses';
import { ApiClient } from '../api/api-client';
import { createChange } from '../api/change';
import { ProblemReport } from '../messages/report';
import { Messages } from '../messages/messages';
import { failureOf } from '../messages/save-failure';
import { SessionState } from './session-state';

/** Signs out this device. It is tried also while Runback can't be reached. */
@Injectable({ providedIn: 'root' })
export class SignOut {
  private readonly api = inject(ApiClient);

  private readonly session = inject(SessionState);

  private readonly messages = inject(Messages);

  private readonly problems = inject(ProblemReport);

  private readonly router = inject(Router);

  run(): void {
    const change = createChange((context) => this.api.post('/auth/sign-out', null, context));
    const attempt = () =>
      change.run().subscribe({
        next: () => this.done(),
        error: (error: unknown) => this.failed(error, attempt),
      });

    attempt();
  }

  private done(): void {
    this.session.end();

    // Unsaved text stays on the device: it goes only after the owner was asked, which comes with
    // the sign-in screens (27).
    void this.router.navigate(addresses.signIn().commands);
  }

  private failed(error: unknown, retry: () => void): void {
    const failure = failureOf(error, 'Signing out');
    const when = new Date();

    this.messages.failed('Signing out failed.', {
      retry,
      seeDetails: failure.hasDetails
        ? () =>
            this.problems.show({
              sentence: 'Runback couldn’t sign out this device.',
              when,
              reference: failure.reference,
            })
        : undefined,
    });
  }
}
