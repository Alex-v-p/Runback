import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  signal,
  untracked,
  viewChildren,
} from '@angular/core';
import { Router } from '@angular/router';

import { addresses } from '../../../core/addresses/addresses';
import { ApiClient } from '../../../core/api/api-client';
import type { components } from '../../../core/api/generated/schema';
import { ERROR_TEXT } from '../../../core/format/errors';
import { Messages } from '../../../core/messages/messages';
import { ServerStatus } from '../../../core/server/server-status';
import { keepAskedPage } from '../../../core/session/require-session';
import { SessionState } from '../../../core/session/session-state';
import { Dialog } from '../../../shared/layers/dialog';
import { FormLine } from '../../../shared/password-form/form-line';
import {
  FORM_LINES,
  FormLineContent,
  FormOutcome,
  createFormRequest,
  reportOf,
} from '../../../shared/password-form/form-request';
import { createNewPassword } from '../../../shared/password-form/new-password';
import { OwnerName } from '../../../shared/password-form/owner-name';
import { PasswordField } from '../../../shared/password-form/password-field';
import { MISSING, newPasswordProblem } from '../../../shared/password-form/password-rules';
import { NoticeBox } from '../../../shared/sign-in-again/notice-box';
import { leaveSignInNotice } from '../../../shared/sign-in-again/sign-in-notice';
import { Button } from '../../../shared/ui/button';

type AuthStatus = components['schemas']['AuthStatus'];

export const PASSWORD_WORDS = {
  wrong: 'That isn’t your current password. Nothing was changed.',
  same: 'This is already your password. Choose a different one.',
  failed: 'Your password wasn’t changed. Every device is still signed in.',
  away: 'Runback can’t be reached',
} as const;

/**
 * Change password (A5). The server checks all fields first, then Runback asks, then it saves. The
 * change signs this device out too, so this part leads to Sign in with the right words.
 */
@Component({
  selector: 'app-password-section',
  imports: [Button, Dialog, FormLine, NoticeBox, OwnerName, PasswordField],
  templateUrl: './password-section.html',
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class PasswordSection {
  private readonly api = inject(ApiClient);

  private readonly router = inject(Router);

  private readonly document = inject(DOCUMENT);

  private readonly session = inject(SessionState);

  private readonly messages = inject(Messages);

  protected readonly serverStatus = inject(ServerStatus);

  protected readonly words = PASSWORD_WORDS;

  protected readonly current = signal('');

  protected readonly fields = createNewPassword();

  protected readonly currentError = signal('');

  protected readonly asking = signal(false);

  private readonly passwordFields = viewChildren(PasswordField);

  /** Stops holding "Sign in again" back; null while nothing is held. */
  private readonly hold = signal<(() => void) | null>(null);

  protected readonly check = createFormRequest<unknown>({
    send: (context) => this.api.post('/auth/password/check', this.body(), context),
    savesNothing: () => [this.current(), this.fields.password()],
    busy: 'Checking…',
    // The next step sends the same values.
    empty: () => {},
    withSession: true,
    pause: {
      limit: 'passwordChange',
      started: () => this.current.set(''),
      ended: () => this.passwordFields()[0].focus(),
    },
    tell: (outcome) => this.checked(outcome),
  });

  protected readonly change = createFormRequest<unknown>({
    send: (context) => this.api.post('/auth/password', this.body(), context),
    busy: 'Changing password…',
    empty: () => {
      this.current.set('');
      this.fields.clear();
    },
    withSession: true,
    tell: (outcome) => this.changed(outcome),
  });

  protected readonly sending = computed(() => !!this.change.busy());

  protected readonly formLine = computed<FormLineContent | null>(() => {
    const outcome = this.check.outcome();

    return outcome ? this.lineOf(outcome, 'Runback couldn’t check your password.') : null;
  });

  protected readonly dialogLine = computed<FormLineContent | null>(() => {
    const outcome = this.change.outcome();

    return outcome ? this.lineOf(outcome, PASSWORD_WORDS.failed) : null;
  });

  /** After an answer nobody can give, pressing again wouldn't help. */
  protected readonly canRetry = computed(() => {
    const outcome = this.change.outcome();

    return !(outcome?.kind === 'answerLost' && !outcome.repeatable);
  });

  constructor() {
    // A look in the background may learn first that the change had worked.
    effect(() => {
      const because = this.session.sessionEnd()?.signed_out_because;

      if (because === 'password_changed' && untracked(this.hold)) {
        untracked(() => this.leaveForSignIn());
      }
    });

    inject(DestroyRef).onDestroy(() => this.release());
  }

  protected press(): void {
    this.check.clearOutcome();
    this.currentError.set(this.current() === '' ? MISSING.password : '');

    const wrongNew = this.fields.check();

    if (this.currentError()) {
      this.passwordFields()[0].focus();
    } else if (wrongNew) {
      this.passwordFields()[wrongNew === 'password' ? 1 : 2].focus();
    } else {
      this.check.submit();
    }
  }

  protected typeCurrent(value: string): void {
    this.current.set(value);
    this.currentError.set('');
  }

  protected confirm(): void {
    // Held from before sending: a 401 must be read before "Sign in again" says anything.
    if (!this.hold()) {
      this.hold.set(this.session.holdSignInAgain());
    }

    this.change.submit();
  }

  protected cancel(): void {
    if (this.sending()) {
      return;
    }

    this.asking.set(false);
    this.check.ready();

    const outcome = this.change.outcome();
    const unanswered = outcome?.kind === 'answerLost' || outcome?.kind === 'notReached';

    if (!unanswered || !this.hold()) {
      this.release();

      return;
    }

    // Without an answer the change may have worked: ask before "Sign in again" may speak.
    this.api.get<AuthStatus>('/auth/status').subscribe({
      next: (status) => {
        if (status.signed_out_because === 'password_changed') {
          this.leaveForSignIn();
        } else {
          this.release();
        }
      },
      error: () => this.release(),
    });
  }

  private body(): components['schemas']['PasswordChange'] {
    return { current_password: this.current(), new_password: this.fields.password() };
  }

  private checked(outcome: FormOutcome<unknown>): void {
    if (outcome.kind === 'saved') {
      this.change.clearOutcome();
      this.asking.set(true);
    } else if (outcome.kind === 'refused') {
      this.refused(outcome.code);
    } else if (outcome.kind === 'signedOut' && outcome.because === 'password_changed') {
      // Only an own change without an answer can have done that here.
      if (this.change.outcome()?.kind === 'answerLost') {
        this.leaveForSignIn();
      }
    }
  }

  private changed(outcome: FormOutcome<unknown>): void {
    if (outcome.kind === 'saved' || outcome.kind === 'savedEarlier') {
      this.leaveForSignIn();
    } else if (outcome.kind === 'signedOut') {
      if (outcome.because === 'password_changed') {
        this.leaveForSignIn();
      } else {
        this.closeQuestion();
      }
    } else if (outcome.kind === 'refused') {
      if (outcome.error.status === 429) {
        this.closeQuestion();
        this.check.pause(outcome.error.retryAfterSeconds ?? 0);
      } else if (this.refused(outcome.code)) {
        this.closeQuestion();
      } else if (!outcome.afterNoAnswer) {
        this.release();
      }
    } else if (outcome.kind === 'notReached' && !outcome.afterNoAnswer) {
      this.release();
    }
  }

  /** Puts a refusal at its field. False when it is about no field. */
  private refused(code: string): boolean {
    if (code === 'wrong_password') {
      this.currentError.set(PASSWORD_WORDS.wrong);
      this.afterRender(() => this.passwordFields()[0].select());

      return true;
    }

    if (code === 'same_password') {
      this.fields.refusePassword(PASSWORD_WORDS.same);
      this.afterRender(() => this.passwordFields()[1].focus());

      return true;
    }

    if (code === 'password_too_short' || code === 'password_too_long') {
      this.fields.refusePassword(newPasswordProblem(this.fields.password()));
      this.afterRender(() => this.passwordFields()[1].focus());

      return true;
    }

    return false;
  }

  /** The fields are grey until the answer is in the page, and a dialog gives the focus back. */
  private afterRender(run: () => void): void {
    setTimeout(run);
  }

  private closeQuestion(): void {
    this.asking.set(false);
    this.check.ready();
    this.release();
  }

  private release(): void {
    this.hold()?.();
    this.hold.set(null);
  }

  private lineOf(outcome: FormOutcome<unknown>, failed: string): FormLineContent | null {
    if (outcome.kind === 'answerLost') {
      const text = outcome.repeatable ? ERROR_TEXT.noAnswer : ERROR_TEXT.unknownResult;

      return { text, problem: null };
    }

    if (outcome.kind === 'notReached') {
      return { text: FORM_LINES.awayAfterNoAnswer, problem: null };
    }

    // What has its own field or box says it there.
    if (outcome.kind !== 'refused' || outcome.error.status === 429 || isAtField(outcome.code)) {
      return null;
    }

    if (outcome.afterNoAnswer) {
      return { text: ERROR_TEXT.unknownResult, problem: null };
    }

    const problem = outcome.error.status >= 500 ? reportOf(failed, outcome.error) : null;

    return { text: failed, problem };
  }

  private leaveForSignIn(): void {
    const view = this.document.defaultView;

    leaveSignInNotice(view, 'passwordChanged');
    keepAskedPage(this.document, addresses.account().commands.join('/').replace('//', '/'));

    // Not `end()`: that is signing out by hand, which removes unsaved text from this device.
    this.session.markSignedOut(this.session.sessionEnd());

    // Their buttons would send requests without a session.
    this.messages.messages().forEach((message) => this.messages.close(message.id));

    void this.router.navigate(addresses.signIn().commands);
  }
}

function isAtField(code: string): boolean {
  return ['wrong_password', 'same_password', 'password_too_short', 'password_too_long'].includes(
    code,
  );
}
