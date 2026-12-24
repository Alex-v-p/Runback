import { HttpContext } from '@angular/common/http';
import { Observable, defer, tap } from 'rxjs';

import { ApiError, NO_ANSWER } from './api-error';
import { REQUEST_NUMBER, SERVER_KEEPS_REQUEST_NUMBERS, newRequestNumber } from './request-number';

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

/**
 * `send` makes the request with the context it is given, which carries the request number, and
 * reads the form at that moment.
 */
export function createChange<Result>(
  send: (context: HttpContext) => Observable<Result>,
): Change<Result> {
  let number = newRequestNumber();

  const contentsChanged = () => {
    number = newRequestNumber();
  };

  return {
    contentsChanged,
    run: () =>
      defer(() => send(new HttpContext().set(REQUEST_NUMBER, number))).pipe(
        // What worked is done: pressing again is a new change.
        tap({ complete: contentsChanged }),
      ),
  };
}

/** Whether Try again may be offered for a change that failed this way. */
export function mayTryAgain(error: unknown): boolean {
  const unanswered = error instanceof ApiError && error.code === NO_ANSWER;

  return !unanswered || SERVER_KEEPS_REQUEST_NUMBERS;
}
