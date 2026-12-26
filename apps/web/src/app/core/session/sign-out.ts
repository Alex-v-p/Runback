import { Injectable, inject } from '@angular/core';
import { Router } from '@angular/router';
import { timeout } from 'rxjs';

import { UnsavedChanges } from '../../shared/layers/unsaved';
import { FORM_LINES } from '../../shared/password-form/form-request';
import { SignOutQuestion } from '../../shared/sign-in-again/sign-out-question';
import { addresses } from '../addresses/addresses';
import { ApiClient } from '../api/api-client';
import { ApiError } from '../api/api-error';
import { Change, REPEATABLE, createChange } from '../api/change';
import { QUIET_CHANGE, UNKNOWN_CODE } from '../api/request-number';
import { ERROR_TEXT } from '../format/errors';
import { Messages } from '../messages/messages';
import { ProblemReport } from '../messages/report';
import { failureOf } from '../messages/save-failure';
import { ServerStatus } from '../server/server-status';
import { SessionState } from './session-state';

const SUBJECT = 'sign-out';

// As for the forms: "Runback is there" is asked before anything is sent (board A1).
const HEALTH_TIMEOUT_MS = 2_000;

/** Signs out this device. It is tried also while Runback can't be reached. */
@Injectable({ providedIn: 'root' })
export class SignOut {
  private readonly api = inject(ApiClient);

  private readonly session = inject(SessionState);

  private readonly messages = inject(Messages);

  private readonly problems = inject(ProblemReport);

  private readonly router = inject(Router);

  private readonly serverStatus = inject(ServerStatus);

  private readonly unsaved = inject(UnsavedChanges);

  private readonly question = inject(SignOutQuestion);

  /** From the first question to the answer: a second Sign out is the same one. */
  private busy = false;

  /** A try got no answer, so this device may be signed out already: nothing is claimed then. */
  private mayBeSignedOut = false;

  run(): void {
    // Quiet: a new look at the library would be asked for without a session.
    const change = createChange<unknown>(
      (context) => this.api.post('/auth/sign-out', null, context.set(QUIET_CHANGE, true)),
      REPEATABLE,
    );

    void this.attempt(change);
  }

  private async attempt(change: Change<unknown>): Promise<void> {
    if (this.busy) {
      return;
    }

    this.busy = true;

    // Asked before the session ends: afterwards the owner could not stay on the page.
    if (!(await this.unsaved.askToLeave()) || !(await this.question.ask())) {
      this.busy = false;

      return;
    }

    // The menu has closed by now, so this is what shows that the press was heard.
    const working = this.messages.working('Signing out…');

    this.api
      .get('/health')
      .pipe(timeout(HEALTH_TIMEOUT_MS))
      .subscribe({
        next: () => this.send(change, working),
        error: () => {
          this.busy = false;
          this.messages.close(working);
          this.serverStatus.check();

          // Nothing was sent now, but an earlier try may have signed this device out.
          const away = this.mayBeSignedOut ? FORM_LINES.awayAfterNoAnswer : ERROR_TEXT.signOutAway;

          this.messages.failed(away, {
            retry: () => void this.attempt(change),
            subject: SUBJECT,
          });
        },
      });
  }

  private send(change: Change<unknown>, working: number): void {
    change.run().subscribe({
      next: () => this.done(),
      error: (error: unknown) => {
        // Signing out needs a session, so 401 means that it has ended already.
        if (error instanceof ApiError && error.status === 401) {
          this.done();

          return;
        }

        this.busy = false;
        this.messages.close(working);

        if (error instanceof ApiError && error.code === UNKNOWN_CODE) {
          // Signing out twice changes nothing, so it is simply sent again, under a new number.
          void this.attempt(change);
        } else {
          this.failed(error, () => void this.attempt(change));
        }
      },
    });
  }

  private done(): void {
    this.busy = false;
    this.mayBeSignedOut = false;

    // Only now is typed text given up, and before the page is left, so that no page asks about it.
    this.unsaved.discardAll();
    this.session.end();

    // Their buttons would send requests without a session.
    this.messages.messages().forEach((message) => this.messages.close(message.id));

    void this.router.navigate(addresses.signIn().commands);
  }

  private failed(error: unknown, retry: () => void): void {
    const failure = failureOf(error, 'Signing out');
    const when = new Date();

    if (failure.kind === 'noAnswer') {
      this.mayBeSignedOut = true;

      this.messages.failed(ERROR_TEXT.signOutNoAnswer, {
        retry,
        subject: SUBJECT,
      });

      return;
    }

    // Runback answered about the session, so what is said of it holds again.
    this.mayBeSignedOut = false;

    this.messages.failed(ERROR_TEXT.signOutFailed, {
      retry,
      subject: SUBJECT,
      seeDetails: () =>
        this.problems.show({
          sentence: 'Runback couldn’t sign you out.',
          when,
          reference: failure.reference,
        }),
    });
  }
}
