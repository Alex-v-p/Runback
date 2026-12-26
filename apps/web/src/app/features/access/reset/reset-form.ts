import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  linkedSignal,
  output,
  signal,
  viewChild,
  viewChildren,
} from '@angular/core';

import { ApiClient } from '../../../core/api/api-client';
import { CodeField } from '../../../shared/password-form/code-field';
import { FormLine } from '../../../shared/password-form/form-line';
import { createFormRequest } from '../../../shared/password-form/form-request';
import { createNewPassword } from '../../../shared/password-form/new-password';
import { OwnerName } from '../../../shared/password-form/owner-name';
import { PasswordField } from '../../../shared/password-form/password-field';
import { resetCodeProblem } from '../../../shared/password-form/password-rules';
import { Button } from '../../../shared/ui/button';
import { ResetRefusal, resetRefusal } from './reset-words';

/** Code, new password twice, one button. No pause: a right code always works. */
@Component({
  selector: 'app-reset-form',
  imports: [Button, CodeField, FormLine, OwnerName, PasswordField],
  template: `
    <form class="flex flex-col gap-4" novalidate (submit)="$event.preventDefault(); press()">
      <!-- No gap of its own above the first field. -->
      <app-owner-name class="contents" />

      <app-code-field
        label="Code from your server"
        kind="reset"
        help="Works once, for 15 minutes. How to make one is above."
        [value]="code()"
        [error]="codeError()"
        [waiting]="request.waiting()"
        (valueChange)="typeCode($event)"
      />

      <app-password-field
        label="New password"
        spoken="the new password"
        autocomplete="new-password"
        help="At least 12 characters. A short sentence is easy to remember."
        [value]="fields.password()"
        [error]="fields.passwordError()"
        [waiting]="request.waiting()"
        (valueChange)="fields.typePassword($event)"
        (left)="fields.leavePassword()"
      />

      <app-password-field
        label="New password again"
        spoken="the new password again"
        autocomplete="new-password"
        [value]="fields.again()"
        [error]="fields.againError()"
        [waiting]="request.waiting()"
        (valueChange)="fields.typeAgain($event)"
        (left)="fields.leaveAgain()"
      />

      <div class="mt-2 flex flex-col">
        <app-form-line [class]="line() ? 'mb-3' : ''" [line]="line()" />

        <button
          appButton="primary"
          type="submit"
          class="min-h-12 w-full phone:min-h-12"
          [busy]="request.busy()"
        >
          Save new password
        </button>
      </div>
    </form>
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ResetForm {
  /** The server has saved the password and signed this browser in. */
  readonly saved = output<void>();

  /** An earlier try was saved, with what was typed then. */
  readonly savedEarlier = output<void>();

  private readonly api = inject(ApiClient);

  protected readonly code = signal('');

  protected readonly fields = createNewPassword();

  private readonly codeField = viewChild.required(CodeField);

  private readonly passwordFields = viewChildren(PasswordField);

  protected readonly request = createFormRequest<unknown>({
    send: (context) =>
      this.api.post(
        '/auth/reset-password',
        { code: this.code(), new_password: this.fields.password() },
        context,
      ),
    busy: 'Saving…',
    answersWithSignIn: true,
    empty: () => {
      this.code.set('');
      this.fields.clear();
    },
    tell: (outcome) => {
      if (outcome.kind === 'saved') {
        this.saved.emit();
      } else if (outcome.kind === 'savedEarlier') {
        this.savedEarlier.emit();
      } else {
        this.showRefusal(resetRefusal(outcome));
      }
    },
  });

  private readonly refusal = computed(() => resetRefusal(this.request.outcome()));

  protected readonly line = computed(() => this.refusal().line);

  /** What the page found itself before sending. */
  private readonly incomplete = signal('');

  private readonly refusedCode = linkedSignal(() => this.refusal().codeError);

  protected readonly codeError = computed(() => this.incomplete() || this.refusedCode());

  /** Whether sending is under way, for the way back to Sign in. */
  readonly sending = computed(() => !!this.request.busy());

  protected typeCode(code: string): void {
    this.code.set(code);
    this.refusedCode.set('');

    if (this.incomplete()) {
      this.incomplete.set(resetCodeProblem(code));
    }
  }

  private showRefusal({ codeError, passwordError }: ResetRefusal): void {
    if (codeError) {
      // Not selected: the code is compared letter by letter.
      this.codeField().focus();
    } else if (passwordError) {
      this.fields.refusePassword(passwordError);

      // The field is grey until the answer is in the page.
      setTimeout(() => this.passwordFields()[0].focus());
    }
  }

  protected press(): void {
    this.request.clearOutcome();
    this.incomplete.set(resetCodeProblem(this.code()));

    const wrongPassword = this.fields.check();

    if (this.incomplete()) {
      this.codeField().focus();
    } else if (wrongPassword) {
      this.passwordFields()[wrongPassword === 'password' ? 0 : 1].focus();
    } else {
      this.request.submit();
    }
  }
}
