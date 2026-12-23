import { DOCUMENT } from '@angular/common';
import { HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { inject } from '@angular/core';
import { catchError, throwError } from 'rxjs';

import { SessionState } from '../session/session-state';
import { CSRF, isApiRequest } from './api-config';
import { toApiError } from './api-error';
import { changeInterceptor } from './change-interceptor';

const SAFE_METHODS = new Set(['GET', 'HEAD', 'OPTIONS']);

/** Adds the CSRF header to requests that change something. */
export const csrfInterceptor: HttpInterceptorFn = (request, next) => {
  const document = inject(DOCUMENT);

  // Only our own API gets the token, never another origin.
  if (SAFE_METHODS.has(request.method) || !isApiRequest(request.url)) {
    return next(request);
  }

  const token = readCookie(document.cookie, CSRF.cookieName);

  if (token === null) {
    return next(request);
  }

  return next(request.clone({ setHeaders: { [CSRF.headerName]: token } }));
};

/** Turns failures into `ApiError` and records that the session has ended on a 401. */
export const apiErrorInterceptor: HttpInterceptorFn = (request, next) => {
  const session = inject(SessionState);

  return next(request).pipe(
    catchError((error: unknown) => {
      if (!(error instanceof HttpErrorResponse)) {
        return throwError(() => error);
      }

      if (error.status === 401 && isApiRequest(request.url)) {
        session.markSignedOut();
      }

      return throwError(() => toApiError(error));
    }),
  );
};

export const apiInterceptors = [changeInterceptor, csrfInterceptor, apiErrorInterceptor];

function readCookie(cookies: string, name: string): string | null {
  const prefix = `${name}=`;
  const match = cookies.split('; ').find((cookie) => cookie.startsWith(prefix));

  return match ? decodeURIComponent(match.slice(prefix.length)) : null;
}
