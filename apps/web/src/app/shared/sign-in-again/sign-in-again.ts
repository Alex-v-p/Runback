import { ChangeDetectionStrategy, Component, Type } from '@angular/core';

import { SignInAgainDialog } from './sign-in-again-dialog';
import { watchSignOutElsewhere } from './sign-out-elsewhere';

// The frame creates nothing of this slice while the owner is signed in, so the other tabs are
// listened for from the moment this file is loaded, which is at the start (app.config.ts).
watchSignOutElsewhere(window);

/** In the first bundle, so the dialog and its form are loaded only when they are needed. */
@Component({
  selector: 'app-sign-in-again',
  imports: [SignInAgainDialog],
  template: `
    @defer (on immediate) {
      <app-sign-in-again-dialog />
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SignInAgain {}

/** What the frame shows as `SIGN_IN_AGAIN`. */
export const signInAgainDialog: Type<unknown> | null = SignInAgain;
