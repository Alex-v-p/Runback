import { DOCUMENT } from '@angular/common';
import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { catchError, map, of, timeout } from 'rxjs';

import { addresses } from '../addresses/addresses';
import { ApiClient } from '../api/api-client';
import { ApiError } from '../api/api-error';
import { SessionState } from './session-state';

// Kept in the browser tab and not in the address of Sign in (rule 92).
const ASKED_PAGE = 'runback.askedPage';

const ANSWER_TIMEOUT_MS = 10_000;

/**
 * Opening a page without a sign-in goes to Sign in. A sign-in that ends later doesn't: Sign in again
 * then opens over the page. Without an answer the page opens and says so itself.
 */
export const requireSession: CanActivateFn = (_route, state) => {
  const session = inject(SessionState);
  const router = inject(Router);
  const document = inject(DOCUMENT);

  if (session.hadSession()) {
    return true;
  }

  // Any request that needs a session answers the question.
  return inject(ApiClient)
    .get('/app-info')
    .pipe(
      timeout(ANSWER_TIMEOUT_MS),
      map(() => true),
      catchError((error: unknown) => {
        if (error instanceof ApiError && error.status === 401) {
          keepAskedPage(document, state.url);

          return of(router.createUrlTree(addresses.signIn().commands));
        }

        return of(true);
      }),
    );
};

/** Before going to Sign in. */
export function keepAskedPage(document: Document, url: string): void {
  document.defaultView?.sessionStorage.setItem(ASKED_PAGE, url);
}

/** For Sign in: the page that was asked for, else Home. Asking forgets it. */
export function takeAskedPage(document: Document): string {
  const storage = document.defaultView?.sessionStorage;
  const asked = storage?.getItem(ASKED_PAGE);

  storage?.removeItem(ASKED_PAGE);

  return asked ?? '/';
}
