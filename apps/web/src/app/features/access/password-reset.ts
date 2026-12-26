import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  Injector,
  afterNextRender,
  effect,
  inject,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { Router } from '@angular/router';

import { addresses } from '../../core/addresses/addresses';
import { ApiClient } from '../../core/api/api-client';
import type { components } from '../../core/api/generated/schema';
import { createLoad } from '../../core/api/load';
import { focusPageTitle } from '../../core/keyboard/focus';
import { takeAskedPage } from '../../core/session/require-session';
import { NoticeBox } from '../../shared/sign-in-again/notice-box';
import { leaveSignInNotice } from '../../shared/sign-in-again/sign-in-notice';
import { Button } from '../../shared/ui/button';
import { Loading } from '../../shared/ui/loading';
import { AccessFrame } from './access-frame';
import { ResetForm } from './reset/reset-form';
import { ResetHelp } from './reset/reset-help';

type AuthStatus = components['schemas']['AuthStatus'];

/** Marks the entry of the browser's history, so that a reload after saving gives Home. */
const SAVED_MARK = 'passwordSaved';

@Component({
  selector: 'app-password-reset-page',
  imports: [AccessFrame, Button, Loading, NoticeBox, ResetForm, ResetHelp],
  template: `
    <app-access-frame
      [wide]="true"
      [heading]="done() ? 'Your new password is saved' : 'Choose a new password'"
      [back]="!done()"
      [backOff]="form()?.sending() ?? false"
      [secureCookies]="status.value()?.secure_cookies ?? null"
      [demo]="status.value()?.demo ?? false"
    >
      <app-loading [load]="status">
        <div class="flex flex-col gap-6">
          @if (done()) {
            <app-notice-box
              tone="ok"
              heading="All other devices are signed out"
              text="You are signed in here. Your library, bookmarks and notes are unchanged."
            />

            <button
              appButton="primary"
              type="button"
              class="min-h-12 w-full phone:min-h-12"
              (click)="openRunback()"
            >
              Open Runback
            </button>
          } @else {
            <app-reset-help />

            <app-reset-form (saved)="showDone()" (savedEarlier)="signInInstead()" />
          }
        </div>
      </app-loading>
    </app-access-frame>
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class PasswordReset {
  private readonly api = inject(ApiClient);

  private readonly router = inject(Router);

  private readonly document = inject(DOCUMENT);

  private readonly injector = inject(Injector);

  protected readonly status = createLoad(() => this.api.get<AuthStatus>('/auth/status'));

  protected readonly form = viewChild(ResetForm);

  protected readonly done = signal(false);

  constructor() {
    const history = this.document.defaultView?.history;

    if (history?.state?.[SAVED_MARK]) {
      this.openRunback();
    }

    effect(() => {
      if (this.status.value()?.setup_required && !untracked(this.done)) {
        void this.router.navigate(addresses.setup().commands, { replaceUrl: true });
      }
    });
  }

  protected showDone(): void {
    const history = this.document.defaultView?.history;

    history?.replaceState({ ...history.state, [SAVED_MARK]: true }, '');

    // This browser is signed in now; an answer of this marks that for the whole app.
    this.api.get('/app-info').subscribe({ error: () => undefined });

    this.done.set(true);
    afterNextRender(() => focusPageTitle(this.document), { injector: this.injector });
  }

  protected signInInstead(): void {
    leaveSignInNotice(this.document.defaultView, 'firstTryWorked');
    void this.router.navigate(addresses.signIn().commands);
  }

  protected openRunback(): void {
    takeAskedPage(this.document);
    void this.router.navigate(addresses.home().commands, { replaceUrl: true });
  }
}
