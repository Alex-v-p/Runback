import { Injectable, signal } from '@angular/core';

/** Whether the API has told us there is no valid session. Sign-in screens react to this. */
@Injectable({ providedIn: 'root' })
export class SessionState {
  private readonly signedOutState = signal(false);

  private readonly hadSessionState = signal(false);

  private readonly endedByOwnerState = signal(false);

  readonly signedOut = this.signedOutState.asReadonly();

  /** A page was opened with a session: when it ends, the owner signs in again over that page. */
  readonly hadSession = this.hadSessionState.asReadonly();

  /** Signed out by hand: that goes to Sign in by itself and keeps no page to return to. */
  readonly endedByOwner = this.endedByOwnerState.asReadonly();

  markSignedOut(): void {
    this.signedOutState.set(true);
  }

  markSignedIn(): void {
    this.signedOutState.set(false);
    this.hadSessionState.set(true);
    this.endedByOwnerState.set(false);
  }

  /** Sign in is on screen, so from here a page without a session leads there again. */
  signInShown(): void {
    this.endedByOwnerState.set(false);
  }

  /** The owner signed out: the next page goes to Sign in. */
  end(): void {
    this.signedOutState.set(true);
    this.hadSessionState.set(false);
    this.endedByOwnerState.set(true);
  }
}
