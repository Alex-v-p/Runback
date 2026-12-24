import { Injectable } from '@angular/core';

/** "Sign out without saving?", asked before this device signs out. */
@Injectable({ providedIn: 'root' })
export class SignOutQuestion {
  /** True: sign out. Until slice D4-T3 asks, the drafts stay on the device after signing out. */
  ask(): Promise<boolean> {
    return Promise.resolve(true);
  }
}
