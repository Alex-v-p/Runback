import { HttpContext } from '@angular/common/http';
import { Observable, catchError, defer, tap, throwError } from 'rxjs';

import { ApiError, NO_ANSWER } from './api-error';
import {
  NUMBER_USED_CODE,
  REQUEST_NUMBER,
  RESULT_KEPT_FOR_MS,
  SAVED_CODE,
  SERVER_KEEPS_REQUEST_NUMBERS,
  UNKNOWN_CODE,
  newRequestNumber,
} from './request-number';

/** One press on a button that saves, with all its tries. */
export interface Change<Result> {
  /** Sends the change; a further call is another try of the same press. */
  run(): Observable<Result>;

  /**
   * Call when something in the form was changed, or for a press after "This changed on another
   * device": the next try is then a new request.
   */
  contentsChanged(): void;
}

// After these the number has nothing more to say.
const SETTLED_CODES: ReadonlySet<string> = new Set([SAVED_CODE, UNKNOWN_CODE, NUMBER_USED_CODE]);

/**
 * `send` makes the request with the context it is given, which carries the request number, and
 * reads the form at that moment.
 */
export function createChange<Result>(
  send: (context: HttpContext) => Observable<Result>,
): Change<Result> {
  let number = newRequestNumber();
  // When the first try without an answer was sent.
  let unansweredSince: number | null = null;

  const contentsChanged = () => {
    number = newRequestNumber();
    unansweredSince = null;
  };

  /** What a failed try says, given the tries before it. */
  const failureOfTry = (error: unknown, sent: string, sentAt: number): unknown => {
    // The answer to what the form no longer says.
    if (sent !== number || !(error instanceof ApiError)) {
      return error;
    }

    if (error.code === NO_ANSWER) {
      unansweredSince ??= sentAt;
    } else if (SETTLED_CODES.has(error.code)) {
      contentsChanged();
    } else if (unansweredSince !== null) {
      // Refused before the server looked at the number.
      if (error.status === 401 || error.status === 403 || error.status === 429) {
        return error.asLaterTry();
      }

      // The server ran this try, so the earlier one had saved nothing.
      unansweredSince = null;
    }

    return error;
  };

  return {
    contentsChanged,
    run: () =>
      defer(() => {
        const sentAt = Date.now();

        // The server has forgotten the result by now, so sending could do it a second time.
        if (unansweredSince !== null && sentAt - unansweredSince >= RESULT_KEPT_FOR_MS) {
          contentsChanged();

          return throwError(() => new ApiError(409, UNKNOWN_CODE, 'Unknown', 'Kept too long.'));
        }

        const sent = number;

        return send(new HttpContext().set(REQUEST_NUMBER, sent)).pipe(
          // What worked is done: pressing again is a new change.
          tap({ complete: () => sent === number && contentsChanged() }),
          catchError((error: unknown) => throwError(() => failureOfTry(error, sent, sentAt))),
        );
      }),
  };
}

/** Whether Try again may be offered for a change that failed this way. */
export function mayTryAgain(error: unknown): boolean {
  const unanswered = error instanceof ApiError && error.code === NO_ANSWER;

  return !unanswered || SERVER_KEEPS_REQUEST_NUMBERS;
}
