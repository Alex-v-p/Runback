import { DOCUMENT } from '@angular/common';
import { HttpErrorResponse, HttpInterceptorFn, HttpResponse } from '@angular/common/http';
import { inject } from '@angular/core';
import { catchError, switchMap, tap, throwError } from 'rxjs';

import { setTimeZone } from '../format/dates';
import { STATUS_PATH, SessionEnding } from '../session/session-end';
import { SessionState } from '../session/session-state';
import { API_BASE_PATH, CSRF, isApiRequest } from './api-config';
import { ApiError, toApiError } from './api-error';
import { changeInterceptor } from './change-interceptor';
import { RUNS_BY_ITSELF } from './request-number';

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

// Answers only with a session, so an answer of it means that there is one.
const SESSION_PROOF = `${API_BASE_PATH}/app-info`;

const SIGN_IN_PATH = `${API_BASE_PATH}/auth/sign-in`;

/**
 * Holds back a refusal for lack of a session until the session is marked, with its reason. It goes
 * first, so that asking doesn't count towards the time a change has for its answer.
 */
export const sessionEndInterceptor: HttpInterceptorFn = (request, next) => {
  if (!isApiRequest(request.url) || request.url === STATUS_PATH) {
    return next(request);
  }

  const ending = inject(SessionEnding);
  const session = inject(SessionState);
  const signIns = session.signInCount;

  // A change the owner asked for. A wrong password at Sign in is no refusal for lack of a session.
  const isAction =
    !SAFE_METHODS.has(request.method) &&
    request.url !== SIGN_IN_PATH &&
    !request.context.get(RUNS_BY_ITSELF);

  return next(request).pipe(
    catchError((error: unknown) => {
      const failure = throwError(() => error);

      if (!(error instanceof ApiError) || error.status !== 401) {
        return failure;
      }

      if (isAction) {
        session.noteRefusal();
      }

      return ending.ended(signIns).pipe(switchMap(() => failure));
    }),
  );
};

/** Turns failures into `ApiError` and notes that there is a session. */
export const apiErrorInterceptor: HttpInterceptorFn = (request, next) => {
  const session = inject(SessionState);

  return next(request).pipe(
    tap((event) => {
      if (event instanceof HttpResponse && request.url === SESSION_PROOF) {
        session.markSignedIn();

        // Before the caller hears of it, so that no page is drawn in another zone first.
        const zone = (event.body as { time_zone?: string } | null)?.time_zone;

        if (zone) {
          setTimeZone(zone);
        }
      }
    }),
    catchError((error: unknown) => {
      if (!(error instanceof HttpErrorResponse)) {
        return throwError(() => error);
      }

      return throwError(() => toApiError(error));
    }),
  );
};

export const apiInterceptors = [
  sessionEndInterceptor,
  changeInterceptor,
  csrfInterceptor,
  apiErrorInterceptor,
];

function readCookie(cookies: string, name: string): string | null {
  const prefix = `${name}=`;
  const match = cookies.split('; ').find((cookie) => cookie.startsWith(prefix));

  return match ? decodeURIComponent(match.slice(prefix.length)) : null;
}
