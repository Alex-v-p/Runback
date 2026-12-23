import { Injectable, signal } from '@angular/core';

/** Whether the API has told us there is no valid session. Sign-in screens react to this. */
@Injectable({ providedIn: 'root' })
export class SessionState {
  private readonly signedOutState = signal(false);

  readonly signedOut = this.signedOutState.asReadonly();

  markSignedOut(): void {
    this.signedOutState.set(true);
  }

  markSignedIn(): void {
    this.signedOutState.set(false);
  }
}
