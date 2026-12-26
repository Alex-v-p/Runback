import { NgTemplateOutlet } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  afterNextRender,
  booleanAttribute,
  inject,
  input,
  viewChild,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { addresses } from '../../core/addresses/addresses';
import { WindowSize } from '../../core/navigation/window-size';
import { FormLine } from '../password-form/form-line';
import { OwnerName } from '../password-form/owner-name';
import { PasswordField } from '../password-form/password-field';
import { Button } from '../ui/button';
import { NoticeBox } from './notice-box';
import type { SignInForm } from './sign-in-form';

/** The form of Sign in; in the dialog the link stands left and the button right (A4). */
@Component({
  selector: 'app-sign-in-fields',
  imports: [Button, FormLine, NgTemplateOutlet, NoticeBox, OwnerName, PasswordField, RouterLink],
  template: `
    <form class="flex flex-col" novalidate (submit)="$event.preventDefault(); form().press()">
      <app-owner-name />

      @if (form().request.paused()) {
        <app-notice-box class="mb-4" tone="pause" heading="Too many tries">
          <span aria-hidden="true">
            Signing in is paused. You can try again in {{ form().request.pauseLeft() }}.
          </span>
        </app-notice-box>
      }

      <!-- Read out when the pause starts and then once a minute. -->
      <p class="sr-only" role="status">
        @if (form().request.paused()) {
          Too many tries. Signing in is paused. You can try again in
          {{ form().request.pauseSpoken() }}.
        }
      </p>

      <app-password-field
        label="Password"
        spoken="the password"
        autocomplete="current-password"
        [value]="form().password()"
        [error]="form().error()"
        [waiting]="form().request.waiting()"
        (valueChange)="form().type($event)"
      />

      @if (inDialog() && !phone()) {
        <ng-container *ngTemplateOutlet="forgotInDialog" />
      }

      <div class="flex flex-col" [class]="inDialog() ? 'mt-4' : 'mt-6 phone:mt-5.5'">
        <app-form-line [class]="form().line() ? 'mb-3' : ''" [line]="form().line()" />

        <button
          appButton="primary"
          type="submit"
          [class]="
            inDialog() ? 'self-end phone:min-h-12 phone:w-full' : 'min-h-12 w-full phone:min-h-12'
          "
          [busy]="form().request.busy()"
          [off]="form().request.paused()"
        >
          Sign in
        </button>
      </div>

      @if (inDialog() && phone()) {
        <ng-container *ngTemplateOutlet="forgotInDialog" />
      }

      @if (!inDialog()) {
        <a
          class="mt-4 inline-flex min-h-11 items-center self-center rounded-control text-control
            font-semibold text-accent no-underline"
          [routerLink]="passwordReset"
        >
          Forgot your password?
        </a>
      }
    </form>

    <!-- A new tab, so that the text on this page stays. -->
    <ng-template #forgotInDialog>
      <a
        class="mt-3 inline-flex min-h-9 items-center self-start rounded-control text-control
          font-semibold text-accent no-underline phone:min-h-11 phone:self-center"
        target="_blank"
        rel="noopener"
        [routerLink]="passwordReset"
      >
        Forgot your password?
      </a>
    </ng-template>
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SignInFields {
  readonly form = input.required<SignInForm>();

  readonly inDialog = input(false, { transform: booleanAttribute });

  private readonly field = viewChild.required(PasswordField);

  protected readonly phone = inject(WindowSize).phone;

  protected readonly passwordReset = addresses.passwordReset().commands;

  constructor() {
    afterNextRender(() => {
      this.form().attach(this.field());

      // A dialog would give the cursor to the hidden name that comes before the field.
      if (this.inDialog()) {
        this.field().focus();
      }
    });
  }
}
