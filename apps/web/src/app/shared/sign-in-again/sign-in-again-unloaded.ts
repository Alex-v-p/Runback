import { DOCUMENT } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router } from '@angular/router';
import { filter } from 'rxjs';

import { addresses } from '../../core/addresses/addresses';
import { ERROR_TEXT } from '../../core/format/errors';
import { keepAskedPage } from '../../core/session/require-session';
import { SessionState } from '../../core/session/session-state';
import { Dialog } from '../layers/dialog';
import { Button } from '../ui/button';
import { signedOutWords } from './signed-out-cause';

// The commands start with "/".
const SIGN_IN_PATH = `/${addresses.signIn().commands.slice(1).join('/')}`;

/**
 * In place of "Sign in again" when its code can't be fetched, such as after an update of Runback.
 * In the first bundle, so it needs nothing that could be missing.
 */
@Component({
  selector: 'app-sign-in-again-unloaded',
  imports: [Button, Dialog],
  template: `
    @if (shown()) {
      <app-dialog heading="Sign in again" (closed)="shown.set(false)">
        <p class="m-0 text-muted">{{ words() }}</p>

        <!-- ASSUMPTION(S-8): no board has this case. -->
        <p class="m-0 text-muted">{{ notLoaded }}</p>

        <button buttons appButton="primary" type="button" size="dialog" (click)="signIn()">
          Sign in
        </button>
      </app-dialog>
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SignInAgainUnloaded {
  private readonly session = inject(SessionState);

  private readonly router = inject(Router);

  private readonly document = inject(DOCUMENT);

  protected readonly shown = signal(true);

  protected readonly words = computed(() => signedOutWords(this.session.sessionEnd()).again);

  protected readonly notLoaded = ERROR_TEXT.partFailed('This dialog');

  constructor() {
    this.router.events
      .pipe(
        filter((event) => event instanceof NavigationEnd),
        takeUntilDestroyed(),
      )
      .subscribe(() => this.shown.set(true));
  }

  /** Loads Runback anew, which also brings the files of a new version. */
  protected signIn(): void {
    keepAskedPage(this.document, this.router.url);
    this.document.defaultView?.location.assign(SIGN_IN_PATH);
  }
}
