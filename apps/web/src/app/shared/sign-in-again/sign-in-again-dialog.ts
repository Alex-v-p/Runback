import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router } from '@angular/router';
import { Subscription, filter, timeout } from 'rxjs';

import { ApiClient } from '../../core/api/api-client';
import type { components } from '../../core/api/generated/schema';
import { ERROR_TEXT } from '../../core/format/errors';
import { Messages } from '../../core/messages/messages';
import { SessionState } from '../../core/session/session-state';
import { Dialog } from '../layers/dialog';
import { SignInFields } from './sign-in-fields';
import { createSignInForm } from './sign-in-form';
import { signedOutWords } from './signed-out-cause';

type AuthStatus = components['schemas']['AuthStatus'];

const CHECK_TIMEOUT_MS = 10_000;

const WELCOME = 'Welcome back. Your text is still here.';

/** What counts as "the next action" after the dialog was closed. */
const ACTION_BUTTONS = 'button[appButton], button[type="submit"]';

/**
 * "Sign in again" over the page (S-2). It lives as long as the sign-in is gone, also while it is
 * closed, so a pause goes on. Nothing that was refused is sent again by itself.
 */
@Component({
  selector: 'app-sign-in-again-dialog',
  imports: [Dialog, SignInFields],
  template: `
    @if (shown()) {
      <app-dialog
        heading="Sign in again"
        [fill]="true"
        [busy]="!!form.request.busy()"
        (closed)="close()"
      >
        <p class="m-0 text-muted">{{ words() }}</p>

        <app-sign-in-fields inDialog [form]="form" />
      </app-dialog>
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SignInAgainDialog {
  private readonly api = inject(ApiClient);

  private readonly session = inject(SessionState);

  private readonly messages = inject(Messages);

  private readonly document = inject(DOCUMENT);

  protected readonly shown = signal(true);

  protected readonly words = computed(() => signedOutWords(this.session.sessionEnd()).again);

  protected readonly form = createSignInForm(() => this.goOn(true));

  /** The question to the server whether this browser is signed in, while it is under way. */
  private check: Subscription | null = null;

  constructor() {
    const destroyRef = inject(DestroyRef);
    const view = this.document.defaultView;

    // Another tab may have signed in, also by saving a new password there.
    const cameBack = () => {
      if (this.document.visibilityState !== 'hidden') {
        this.goOn(false);
      }
    };

    // ASSUMPTION(D4-23): the session doesn't tell that a later action was refused, so the next
    // press of a button, sent form or other page brings the closed dialog back.
    const acted = (event: Event) => {
      const isAction =
        event.type === 'submit' || (event.target as Element).closest?.(ACTION_BUTTONS);

      if (!this.shown() && isAction) {
        // After the action has run.
        setTimeout(() => this.shown.set(true));
      }
    };

    view?.addEventListener('focus', cameBack);
    this.document.addEventListener('visibilitychange', cameBack);
    this.document.addEventListener('click', acted, { capture: true });
    this.document.addEventListener('submit', acted, { capture: true });

    destroyRef.onDestroy(() => {
      view?.removeEventListener('focus', cameBack);
      this.document.removeEventListener('visibilitychange', cameBack);
      this.document.removeEventListener('click', acted, { capture: true });
      this.document.removeEventListener('submit', acted, { capture: true });
    });

    inject(Router)
      .events.pipe(
        filter((event) => event instanceof NavigationEnd),
        takeUntilDestroyed(),
      )
      .subscribe(() => this.shown.set(true));

    this.api
      .get<AuthStatus>('/auth/status')
      .pipe(takeUntilDestroyed())
      .subscribe({
        next: (status) => {
          if (status.sign_in_pause_seconds) {
            this.form.request.pause(status.sign_in_pause_seconds);
          }
        },
        // The form says by itself when Runback can't be reached.
        error: () => undefined,
      });
  }

  protected close(): void {
    this.form.forget();
    this.shown.set(false);
  }

  /** An answer of this request means that there is a session, and the frame takes the dialog away. */
  private goOn(justSignedIn: boolean): void {
    // After an own sign-in the form waits for this answer, so an older check doesn't stand in.
    if (this.check && !justSignedIn) {
      return;
    }

    this.check?.unsubscribe();
    this.check = this.api
      .get('/app-info')
      .pipe(timeout(CHECK_TIMEOUT_MS))
      .subscribe({
        next: () => {
          this.check = null;
          this.messages.worked(WELCOME, { actions: [{ label: 'Close', run: () => undefined }] });
        },
        error: () => {
          this.check = null;

          if (justSignedIn) {
            this.form.request.ready();
            this.messages.failed(ERROR_TEXT.noAnswer, { retry: () => this.goOn(true) });
          }
        },
      });
  }
}
