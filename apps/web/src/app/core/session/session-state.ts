import { Injectable, computed, signal } from '@angular/core';

import type { components } from '../api/generated/schema';

type AuthStatus = components['schemas']['AuthStatus'];

/** What the server says about a sign-in that ended. */
export type SessionEnd = Pick<
  AuthStatus,
  'signed_out_because' | 'session_idle_days' | 'session_max_days'
>;

/** Whether the API has told us there is no valid session. Sign-in screens react to this. */
@Injectable({ providedIn: 'root' })
export class SessionState {
  private readonly signedOutState = signal(false);

  private readonly hadSessionState = signal(false);

  private readonly endedByOwnerState = signal(false);

  private readonly endState = signal<SessionEnd | null>(null);

  /** Counts the sign-ins seen, to tell an old reason from one about the present session. */
  private signIns = 0;

  readonly signedOut = this.signedOutState.asReadonly();

  /** A page was opened with a session: when it ends, the owner signs in again over that page. */
  readonly hadSession = this.hadSessionState.asReadonly();

  /** Signed out by hand: that goes to Sign in by itself and keeps no page to return to. */
  readonly endedByOwner = this.endedByOwnerState.asReadonly();

  /** Why the sign-in ended; null while it holds, or when the server couldn't be asked. */
  readonly sessionEnd = this.endState.asReadonly();

  private readonly refusalState = signal(0);

  private readonly holdState = signal(0);

  /** Counts the changes that were refused for lack of a session. */
  readonly refusals = this.refusalState.asReadonly();

  /** While true, "Sign in again" stays away. */
  readonly signInAgainHeld = computed(() => this.holdState() > 0);

  get signInCount(): number {
    return this.signIns;
  }

  markSignedOut(end: SessionEnd | null = null): void {
    this.endState.set(end);
    this.signedOutState.set(true);
  }

  noteRefusal(): void {
    this.refusalState.update((count) => count + 1);
  }

  /**
   * For a page that can't say yet what happened, such as a password change without an answer (A5).
   * Returns how to stop holding.
   */
  holdSignInAgain(): () => void {
    let held = true;

    this.holdState.update((count) => count + 1);

    return () => {
      if (held) {
        held = false;
        this.holdState.update((count) => count - 1);
      }
    };
  }

  markSignedIn(): void {
    this.signIns += 1;
    this.endState.set(null);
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
    this.endState.set(null);
    this.signedOutState.set(true);
    this.hadSessionState.set(false);
    this.endedByOwnerState.set(true);
  }
}
