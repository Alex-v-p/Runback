import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  afterNextRender,
  computed,
  effect,
  inject,
  untracked,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Router } from '@angular/router';
import { switchMap } from 'rxjs';

import { addresses } from '../../core/addresses/addresses';
import { ApiClient } from '../../core/api/api-client';
import { CSRF } from '../../core/api/api-config';
import type { components } from '../../core/api/generated/schema';
import { createLoad } from '../../core/api/load';
import { Drafts } from '../../core/drafts/drafts';
import { takeAskedPage } from '../../core/session/require-session';
import { SessionState } from '../../core/session/session-state';
import { NoticeBox } from '../../shared/sign-in-again/notice-box';
import { SignInFields } from '../../shared/sign-in-again/sign-in-fields';
import { createSignInForm } from '../../shared/sign-in-again/sign-in-form';
import { takeSignInNotice } from '../../shared/sign-in-again/sign-in-notice';
import { Loading } from '../../shared/ui/loading';
import { AccessFrame } from './access-frame';
import { signInNotice } from './sign-in/sign-in-notices';

type AuthStatus = components['schemas']['AuthStatus'];

@Component({
  selector: 'app-sign-in-page',
  imports: [AccessFrame, Loading, NoticeBox, SignInFields],
  template: `
    <app-access-frame
      heading="Sign in"
      [secureCookies]="status.value()?.secure_cookies ?? null"
      [demo]="status.value()?.demo ?? false"
    >
      <app-loading [load]="status">
        <div class="flex flex-col gap-6">
          @if (notice(); as shown) {
            <app-notice-box [tone]="shown.tone" [heading]="shown.title" [text]="shown.text" />
          }

          <app-sign-in-fields [form]="form" />
        </div>
      </app-loading>
    </app-access-frame>
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SignIn {
  private readonly api = inject(ApiClient);

  private readonly router = inject(Router);

  private readonly document = inject(DOCUMENT);

  private readonly drafts = inject(Drafts);

  private readonly destroyRef = inject(DestroyRef);

  protected readonly status = createLoad(() => this.api.get<AuthStatus>('/auth/status'));

  protected readonly form = createSignInForm(() => this.goOnIfSignedIn());

  private readonly signedOutHere = inject(SessionState).endedByOwner();

  private readonly left =
    takeSignInNotice(this.document.defaultView) ?? (this.signedOutHere ? 'signedOut' : null);

  private readonly sentASignIn = this.document.cookie.includes(`${CSRF.cookieName}=`);

  protected readonly notice = computed(() => {
    const status = this.status.value();

    return status ? signInNotice(this.left, status, this.sentASignIn) : null;
  });

  private pauseTaken = false;

  constructor() {
    const view = this.document.defaultView;

    // Another tab may have signed in meanwhile.
    const cameBack = () => {
      if (this.document.visibilityState !== 'hidden') {
        this.goOnIfSignedIn();
      }
    };

    view?.addEventListener('focus', cameBack);
    this.document.addEventListener('visibilitychange', cameBack);

    this.destroyRef.onDestroy(() => {
      view?.removeEventListener('focus', cameBack);
      this.document.removeEventListener('visibilitychange', cameBack);
    });

    effect(() => {
      const status = this.status.value();

      if (status) {
        untracked(() => this.arrived(status));
      }
    });

    afterNextRender(() => {
      // Once more, after the page that was left has kept what it held.
      if (this.signedOutHere) {
        this.drafts.removeAll();
      }
    });

    this.goOnIfSignedIn();
  }

  private arrived(status: AuthStatus): void {
    if (status.setup_required) {
      void this.router.navigate(addresses.setup().commands, { replaceUrl: true });

      return;
    }

    // Only the first answer: the form counts by itself from then on.
    if (!this.pauseTaken && status.sign_in_pause_seconds) {
      this.form.request.pause(status.sign_in_pause_seconds);
    }

    this.pauseTaken = true;
  }

  /** The page that was asked for, or the step of setup that is still to do. */
  private goOnIfSignedIn(): void {
    this.api
      .get('/app-info')
      .pipe(
        switchMap(() => this.api.get<AuthStatus>('/auth/status')),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe({
        next: (status) => this.goOn(status),
        // Not signed in, or Runback is away: the form stays.
        error: () => undefined,
      });
  }

  private goOn(status: AuthStatus): void {
    if (!status.setup_finished) {
      const step = status.demo ? 'demo' : 'folders';

      void this.router.navigate(addresses.setup(step).commands, { replaceUrl: true });

      return;
    }

    void this.router.navigateByUrl(takeAskedPage(this.document), { replaceUrl: true });
  }
}
