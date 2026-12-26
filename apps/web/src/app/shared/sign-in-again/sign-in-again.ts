import { ChangeDetectionStrategy, Component, Type, inject } from '@angular/core';

import { SessionState } from '../../core/session/session-state';

import { SignInAgainDialog } from './sign-in-again-dialog';
import { SignInAgainUnloaded } from './sign-in-again-unloaded';
import { watchSignOutElsewhere } from './sign-out-elsewhere';

// The frame creates nothing of this slice while the owner is signed in, so the other tabs are
// listened for from the moment this file is loaded, which is at the start (app.config.ts).
watchSignOutElsewhere(window);

// Fetched while the owner is signed in, so that it is there when a sign-in ends, also when Runback
// was updated or the connection dropped meanwhile. A failure shows at the defer block below.
setTimeout(() => void import('./sign-in-again-dialog').catch(() => undefined));

/** In the first bundle, so the dialog and its form are loaded only when they are needed. */
@Component({
  selector: 'app-sign-in-again',
  imports: [SignInAgainDialog, SignInAgainUnloaded],
  template: `
    @if (!session.signInAgainHeld()) {
      @defer (on immediate) {
        <app-sign-in-again-dialog />
      } @error {
        <app-sign-in-again-unloaded />
      }
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SignInAgain {
  protected readonly session = inject(SessionState);
}

/** What the frame shows as `SIGN_IN_AGAIN`. */
export const signInAgainDialog: Type<unknown> | null = SignInAgain;
