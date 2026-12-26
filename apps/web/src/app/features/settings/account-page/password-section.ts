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
import { UNREACHABLE_REASON } from '../../../core/availability/reasons';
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

/** An own change that got no answer, so it may have worked. */
interface Unanswered {
  /** Another new password was typed since it was sent. */
  retyped: boolean;
}

export const PASSWORD_WORDS = {
  wrong: 'That isn’t your current password. Nothing was changed.',
  same: 'This is already your password. Choose a different one.',
  failed: 'Your password wasn’t changed. Every device is still signed in.',
  away: UNREACHABLE_REASON,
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
  private hold: (() => void) | null = null;

  /** Kept until a later answer settles it, also after the question was closed. */
  private readonly unanswered = signal<Unanswered | null>(null);

  /** A 429 that didn't say how long. */
  private readonly untimedPause = signal(false);

  private left = false;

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
    if (this.untimedPause()) {
      return { text: FORM_LINES.pausedUntimed, problem: null };
    }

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
    // While an own change has no answer, a sign-in that ends may be its doing.
    effect(() => {
      const signedOut = this.session.signedOut();
      const because = this.session.sessionEnd()?.signed_out_because;
      const reachable = !this.serverStatus.isAway();

      if (!this.unanswered() || !signedOut) {
        return;
      }

      untracked(() => {
        if (because === 'password_changed') {
          this.leaveForSignIn();
        } else if (because) {
          this.release();
        } else if (reachable) {
          // The reason couldn't be asked when the sign-in ended.
          this.askWhy();
        }
      });
    });

    inject(DestroyRef).onDestroy(() => this.release());
  }

  protected press(): void {
    this.check.clearOutcome();
    this.untimedPause.set(false);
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

  protected typeNew(value: string): void {
    this.fields.typePassword(value);

    if (this.unanswered()) {
      this.unanswered.set({ retyped: true });
    }
  }

  protected confirm(): void {
    // Held from before sending: a 401 must be read before "Sign in again" says anything.
    this.hold ??= this.session.holdSignInAgain();

    this.change.submit();
  }

  protected cancel(): void {
    if (this.sending()) {
      return;
    }

    this.closeQuestion();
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
    } else if (outcome.kind === 'paused' && outcome.seconds === null) {
      this.untimedPause.set(true);
    }

    // A sign-in that ended is read by the effect: only an own change makes it "your password".
  }

  private changed(outcome: FormOutcome<unknown>): void {
    if (outcome.kind === 'saved') {
      // What is on screen now is what was saved.
      this.unanswered.set(null);
      this.leaveForSignIn();
    } else if (outcome.kind === 'savedEarlier') {
      this.leaveForSignIn();
    } else if (outcome.kind === 'signedOut') {
      // Without an own try before this one, somebody else changed the password.
      if (this.unanswered() && outcome.because === 'password_changed') {
        this.leaveForSignIn();
      } else {
        this.closeQuestion();
      }
    } else if (outcome.kind === 'refused') {
      this.changeRefused(outcome);
    } else if (outcome.kind === 'answerLost') {
      // Not repeatable: an answer about an earlier try, so what was typed since stays noted.
      if (outcome.repeatable || !this.unanswered()) {
        this.unanswered.set({ retyped: false });
      }
    } else if (outcome.kind === 'notReached' && !this.unanswered()) {
      this.release();
    }
  }

  private changeRefused(outcome: FormOutcome<unknown> & { kind: 'refused' }): void {
    if (!outcome.afterNoAnswer) {
      // The server ran it, so no earlier try was saved.
      this.unanswered.set(null);
    }

    if (outcome.error.status === 429) {
      const seconds = outcome.error.retryAfterSeconds;

      this.closeQuestion();

      if (seconds) {
        this.check.pause(seconds);
      } else {
        this.untimedPause.set(true);
      }
    } else if (this.refused(outcome.code)) {
      this.closeQuestion();
    } else if (!this.unanswered()) {
      this.release();
    }
  }

  /** Puts a refusal at its field. False when it is about no field. */
  private refused(code: string): boolean {
    // The server doesn't read a current password over 1024 characters; the new one can't be that long.
    if (code === 'wrong_password' || code === 'validation_failed') {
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

  /** "Sign in again" stays held back while an own change has no answer. */
  private closeQuestion(): void {
    this.asking.set(false);
    this.check.ready();

    if (!this.unanswered()) {
      this.release();
    }
  }

  private release(): void {
    this.hold?.();
    this.hold = null;
  }

  private askWhy(): void {
    this.api.get<AuthStatus>('/auth/status').subscribe({
      next: (status) => {
        if (status.signed_out_because === 'password_changed') {
          this.leaveForSignIn();
        } else {
          this.release();
        }
      },
      // Asked again when Runback is reached again.
      error: () => undefined,
    });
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
    if (this.left) {
      return;
    }

    this.left = true;

    const view = this.document.defaultView;
    const retyped = this.unanswered()?.retyped;

    // No password stays behind, also when Sign in can't be opened.
    this.current.set('');
    this.fields.clear();
    this.check.forget();
    this.asking.set(false);

    leaveSignInNotice(view, retyped ? 'firstTryWorked' : 'passwordChanged');
    keepAskedPage(this.document, addresses.account().commands.join('/').replace('//', '/'));

    // Not `end()`: that is signing out by hand, which removes unsaved text from this device.
    this.session.markSignedOut(this.session.sessionEnd());

    // Their buttons would send requests without a session.
    this.messages.messages().forEach((message) => this.messages.close(message.id));

    void this.router.navigate(addresses.signIn().commands);
  }
}

function isAtField(code: string): boolean {
  return [
    'wrong_password',
    'validation_failed',
    'same_password',
    'password_too_short',
    'password_too_long',
  ].includes(code);
}
