import { HttpInterceptorFn, HttpResponse } from '@angular/common/http';
import { Injector, inject } from '@angular/core';
import { TimeoutError, catchError, tap, throwError, timeout } from 'rxjs';

import { ERROR_TEXT } from '../format/errors';
import { SharedLook } from '../refresh/shared-look';
import { ServerStatus } from '../server/server-status';
import { isApiRequest } from './api-config';
import { ApiError, NO_ANSWER, isNoAnswerStatus } from './api-error';
import {
  QUIET_CHANGE,
  REQUEST_NUMBER,
  REQUEST_NUMBER_HEADER,
  newRequestNumber,
} from './request-number';

const SAFE_METHODS = new Set(['GET', 'HEAD', 'OPTIONS']);

const ANSWER_TIMEOUT_MS = 10_000;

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
        (error instanceof ApiError && isNoAnswerStatus(error.status));

      if (!unanswered) {
        return throwError(() => error);
      }

      injector.get(ServerStatus).check();

      return throwError(() => new ApiError(0, NO_ANSWER, 'No answer', ERROR_TEXT.noAnswer));
    }),
  );
};
