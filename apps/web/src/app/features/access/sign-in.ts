import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  afterNextRender,
  computed,
  effect,
  inject,
  signal,
  untracked,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Router } from '@angular/router';
import { Subscription, switchMap, timeout } from 'rxjs';

import { addresses } from '../../core/addresses/addresses';
import { ApiClient } from '../../core/api/api-client';
import { CSRF } from '../../core/api/api-config';
import { ApiError } from '../../core/api/api-error';
import type { components } from '../../core/api/generated/schema';
import { createLoad } from '../../core/api/load';
import { Drafts } from '../../core/drafts/drafts';
import { ERROR_TEXT } from '../../core/format/errors';
import { Announcer } from '../../core/messages/announcer';
import { Messages } from '../../core/messages/messages';
import { askedPage, forgetAskedPage } from '../../core/session/require-session';
import { SessionState } from '../../core/session/session-state';
import { NoticeBox } from '../../shared/sign-in-again/notice-box';
import { SignInFields } from '../../shared/sign-in-again/sign-in-fields';
import { createSignInForm } from '../../shared/sign-in-again/sign-in-form';
import { takeSignInNotice } from '../../shared/sign-in-again/sign-in-notice';
import { Loading } from '../../shared/ui/loading';
import { AccessFrame } from './access-frame';
import { signInNotice } from './sign-in/sign-in-notices';

type AuthStatus = components['schemas']['AuthStatus'];

const CHECK_TIMEOUT_MS = 10_000;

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
        <!-- A browser that is signed in already sees no form (A6). -->
        @if (checked()) {
          <div class="flex flex-col gap-6">
            @if (notice(); as shown) {
              <app-notice-box [tone]="shown.tone" [heading]="shown.title" [text]="shown.text" />
            }

            <app-sign-in-fields [form]="form" />
          </div>
        }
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

  private readonly messages = inject(Messages);

  private readonly destroyRef = inject(DestroyRef);

  protected readonly status = createLoad(() => this.api.get<AuthStatus>('/auth/status'));

  protected readonly form = createSignInForm(() => this.goOnIfSignedIn(true));

  private readonly signedOutHere = inject(SessionState).endedByOwner();

  private readonly left =
    takeSignInNotice(this.document.defaultView) ?? (this.signedOutHere ? 'signedOut' : null);

  private readonly sentASignIn = this.document.cookie.includes(`${CSRF.cookieName}=`);

  /** What the first check found: not signed in, or nothing because it failed. */
  protected readonly checked = signal<'signedOut' | 'unknown' | null>(null);

  protected readonly notice = computed(() => {
    const status = this.status.value();

    if (!status) {
      return null;
    }

    // Without an answer of the check, this browser may well be signed in.
    const sentASignIn = this.checked() === 'signedOut' && this.sentASignIn;

    return signInNotice(this.left, status, sentASignIn);
  });

  private pauseTaken = false;

  /** The check under way. Coming back to a tab gives two events, which are one check. */
  private check: Subscription | null = null;

  /** The page is being left, so nothing sends the owner elsewhere once more. */
  private leaving = false;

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

    const announcer = inject(Announcer);

    // The box comes after the focus is on the title, so it is said besides.
    let said = '';

    effect(() => {
      const notice = this.checked() ? this.notice() : null;

      if (notice && notice.title !== said) {
        said = notice.title;
        announcer.say(`${notice.title}. ${notice.text}`);
      }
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
  private goOnIfSignedIn(afterOwnSignIn = false): void {
    // After an own sign-in the form waits for this answer, so an older check doesn't stand in.
    if (this.leaving || (this.check && !afterOwnSignIn)) {
      return;
    }

    this.check?.unsubscribe();
    this.check = this.api
      .get('/app-info')
      .pipe(
        switchMap(() => this.api.get<AuthStatus>('/auth/status')),
        timeout(CHECK_TIMEOUT_MS),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe({
        next: (status) => {
          this.check = null;
          this.goOn(status);
        },
        error: (error: unknown) => {
          this.check = null;

          const signedOut = error instanceof ApiError && error.status === 401;

          this.checked.set(signedOut ? 'signedOut' : 'unknown');

          // Otherwise: not signed in, or Runback is away, and the form just stays.
          if (afterOwnSignIn) {
            this.offerAnotherTry();
          }
        },
      });
  }

  private offerAnotherTry(): void {
    this.form.request.ready();
    this.messages.failed(ERROR_TEXT.noAnswer, { retry: () => this.goOnIfSignedIn(true) });
  }

  private goOn(status: AuthStatus): void {
    this.leaving = true;

    if (!status.setup_finished) {
      const step = status.demo ? 'demo' : 'folders';

      void this.router.navigate(addresses.setup(step).commands, { replaceUrl: true });

      return;
    }

    this.openAskedPage();
  }

  /** Kept until it has opened, so that a page that doesn't open can be asked for again. */
  private openAskedPage(): void {
    void this.router
      .navigateByUrl(askedPage(this.document), { replaceUrl: true })
      .then((opened) => {
        // A page that finds no session leads back here, and is still wanted.
        if (opened && !this.router.url.startsWith('/sign-in')) {
          forgetAskedPage(this.document);
        } else {
          this.leaving = false;
        }
      })
      .catch(() => (this.leaving = false));
  }
}
