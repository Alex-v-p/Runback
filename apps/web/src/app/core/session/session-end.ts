import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable, ReplaySubject, catchError, map, of, share, tap, timeout } from 'rxjs';

import { API_BASE_PATH } from '../api/api-config';
import { SessionEnd, SessionState } from './session-state';

export const STATUS_PATH = `${API_BASE_PATH}/auth/status`;

const STATUS_TIMEOUT_MS = 10_000;

/**
 * The one order when the server says there is no session: first ask why, then mark it, and only
 * then let the caller hear of it. So nothing is said or opened before the reason is known.
 */
@Injectable({ providedIn: 'root' })
export class SessionEnding {
  private readonly http = inject(HttpClient);

  private readonly session = inject(SessionState);

  /** Shared by everything that is refused while the reason is asked for. */
  private asking: Observable<void> | null = null;

  /** `signIns` is `SessionState.signInCount` from when the refused request was sent. */
  ended(signIns: number): Observable<void> {
    // Signed in again since: the refusal is about the sign-in before.
    if (signIns !== this.session.signInCount) {
      return of(undefined);
    }

    // Without a session on this visit there is nothing to sign in "again" over, and Sign in asks
    // for itself. A session that is marked already has been asked about.
    if (!this.session.hadSession() || this.session.signedOut()) {
      if (!this.session.signedOut()) {
        this.session.markSignedOut();
      }

      return of(undefined);
    }

    this.asking ??= this.ask();

    return this.asking;
  }

  private ask(): Observable<void> {
    const signIns = this.session.signInCount;

    return this.http.get<SessionEnd>(STATUS_PATH).pipe(
      timeout(STATUS_TIMEOUT_MS),
      catchError(() => of(null)),
      tap((end) => {
        this.asking = null;

        // Signed in meanwhile, or signed out by hand: the reason is about something else.
        if (signIns === this.session.signInCount && !this.session.endedByOwner()) {
          this.session.markSignedOut(end);
        }
      }),
      map(() => undefined),
      // Goes on when a caller stops waiting, so that the session is still marked.
      share({
        connector: () => new ReplaySubject<void>(1),
        resetOnComplete: false,
        resetOnError: false,
        resetOnRefCountZero: false,
      }),
    );
  }
}
