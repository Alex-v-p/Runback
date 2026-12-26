import { HttpInterceptorFn, HttpResponse } from '@angular/common/http';
import { Injector, inject } from '@angular/core';
import { TimeoutError, catchError, tap, throwError, timeout } from 'rxjs';

import { ERROR_TEXT } from '../format/errors';
import { SharedLook } from '../refresh/shared-look';
import { ServerStatus } from '../server/server-status';
import { isApiRequest } from './api-config';
import { ApiError, NO_ANSWER, isNoAnswerStatus } from './api-error';
import {
  NUMBER_USED_CODE,
  QUIET_CHANGE,
  REQUEST_NUMBER,
  REQUEST_NUMBER_HEADER,
  SAVED_CODE,
  UNKNOWN_CODE,
  newRequestNumber,
} from './request-number';

const SAFE_METHODS = new Set(['GET', 'HEAD', 'OPTIONS']);

const ANSWER_TIMEOUT_MS = 10_000;

// Answers of the server itself that leave open whether it was saved, as no answer does.
const STILL_OPEN_CODES: ReadonlySet<string> = new Set([
  'request_still_running',
  'database_unavailable',
]);

// It is or may be saved, so the page has to show what is there now.
const LOOK_AGAIN_CODES: ReadonlySet<string> = new Set([SAVED_CODE, UNKNOWN_CODE, NUMBER_USED_CODE]);

/**
 * What every change has in common: its request number, at most 10 seconds for an answer, and a
 * new look at the library after it worked. Goes before the error interceptor.
 */
export const changeInterceptor: HttpInterceptorFn = (request, next) => {
  if (SAFE_METHODS.has(request.method) || !isApiRequest(request.url)) {
    return next(request);
  }

  // Asked for when needed: both services make requests of their own.
  const injector = inject(Injector);
  const number = request.context.get(REQUEST_NUMBER) ?? newRequestNumber();

  return next(request.clone({ setHeaders: { [REQUEST_NUMBER_HEADER]: number } })).pipe(
    timeout(ANSWER_TIMEOUT_MS),
    tap((event) => {
      if (event instanceof HttpResponse && !request.context.get(QUIET_CHANGE)) {
        injector.get(SharedLook).lookNow();
      }
    }),
    catchError((error: unknown) => {
      // Without an answer of the server itself nobody knows whether it was saved.
      const unanswered =
        error instanceof TimeoutError ||
        (error instanceof ApiError &&
          (isNoAnswerStatus(error.status) || STILL_OPEN_CODES.has(error.code)));

      if (!unanswered) {
        const changed = error instanceof ApiError && LOOK_AGAIN_CODES.has(error.code);

        if (changed && !request.context.get(QUIET_CHANGE)) {
          injector.get(SharedLook).lookNow();
        }

        return throwError(() => error);
      }

      injector.get(ServerStatus).check();

      return throwError(() => new ApiError(0, NO_ANSWER, 'No answer', ERROR_TEXT.noAnswer));
    }),
  );
};
