import { HttpContext } from '@angular/common/http';
import { Observable, catchError, concatMap, defer, map, of, tap, throwError } from 'rxjs';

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

/**
 * The rule for an open try (one whose answer got lost) when the owner has typed on:
 *
 * 1. A new request is only sent once it is known what became of the open one. To learn that, the
 *    open one is repeated as it was, under its own number: the server then does it, or tells.
 * 2. Not saved: the new contents go, as a new request.
 * 3. Saved, or nobody can say: `beforeNew` decides. Without it nothing more is sent, so that
 *    something new is never made twice.
 * 4. Still running, or refused before the server looked at the number: it stays open. The new
 *    contents wait for the next press, and nothing is called refused or not saved.
 */
export type EarlierTry<Result> =
  | { kind: 'saved'; result: Result }
  /** Saved, but what the server answered is gone. */
  | { kind: 'savedWithoutAnswer' }
  | { kind: 'unknown' };

/**
 * Called before new contents are sent after an earlier try that is or may be saved. True: `send`
 * is called for them, and must change what the earlier try made, not make it once more. False: the
 * press ends with what is known of the earlier try, and the new contents are not sent.
 */
export type BeforeNew<Result> = (earlier: EarlierTry<Result>) => Observable<boolean>;

/** For a change that leaves the same behind however often it is made, such as a new name. */
export const REPEATABLE: BeforeNew<unknown> = () => of(true);

/** One press on a button that saves, with all its tries. */
export interface Change<Result> {
  /** Sends the change; a further call is another try of the same press. */
  run(): Observable<Result>;

  /**
   * Call when something in the form was changed, or for a press after "This changed on another
   * device": the next try is then a new request. An open try is not forgotten.
   */
  contentsChanged(): void;
}

/** A try whose answer got lost. */
interface OpenTry<Result> {
  number: string;
  /** Sends the very same contents again, whatever the form says by now. */
  request: Observable<Result>;
  /** When it was first sent. */
  since: number;
}

type Outcome<Result> = { result: Result } | { error: unknown };

/**
 * `send` makes the request with the context it is given, which carries the request number, and
 * reads the form at that moment.
 */
export function createChange<Result>(
  send: (context: HttpContext) => Observable<Result>,
  beforeNew: BeforeNew<Result> = () => of(false),
): Change<Result> {
  /** Of what the form says now. */
  let number = newRequestNumber();
  let open: OpenTry<Result> | null = null;
  /** An earlier try that is or may be saved, while nothing was decided about new contents. */
  let earlier: EarlierTry<Result> | null = null;

  const contentsChanged = () => {
    number = newRequestNumber();
  };

  const sendNew = (): Observable<Result> => {
    const sent = number;
    const since = Date.now();
    const request = send(new HttpContext().set(REQUEST_NUMBER, sent));

    return request.pipe(
      // What worked is done: pressing again is a new change.
      tap({ complete: () => sent === number && contentsChanged() }),
      catchError((error: unknown) => {
        if (error instanceof ApiError && error.code === NO_ANSWER) {
          open = { number: sent, request, since };
        } else {
          earlier = earlierTryIn(error);
        }

        return throwError(() => error);
      }),
    );
  };

  /** Rule 3. */
  const decide = (found: EarlierTry<Result>): Observable<Result> => {
    earlier = found;

    return beforeNew(found).pipe(
      concatMap((goesOn) => {
        if (!goesOn && found.kind !== 'saved') {
          return throwError(() => errorOf(found.kind));
        }

        earlier = null;
        contentsChanged();

        return !goesOn && found.kind === 'saved' ? of(found.result) : sendNew();
      }),
    );
  };

  /** Ends the press with the open try itself, or goes on to the new contents. */
  const afterRepeat = (
    { number: repeated }: OpenTry<Result>,
    outcome: Outcome<Result>,
    hasNewContents: boolean,
  ): Observable<Result> => {
    if ('result' in outcome) {
      open = null;

      if (hasNewContents) {
        return decide({ kind: 'saved', result: outcome.result });
      }

      if (repeated === number) {
        contentsChanged();
      }

      return of(outcome.result);
    }

    const { error } = outcome;

    if (!(error instanceof ApiError) || error.code === NO_ANSWER) {
      return throwError(() => error);
    }

    if (saysNothingOfEarlierTry(error)) {
      return throwError(() => error.asLaterTry());
    }

    open = null;

    const found = earlierTryIn(error);

    if (found && hasNewContents) {
      return decide(found);
    }

    earlier = found;

    // The server ran it now, so it had not been saved before.
    return !found && hasNewContents ? sendNew() : throwError(() => error);
  };

  const run = (): Observable<Result> => {
    if (earlier) {
      return decide(earlier);
    }

    if (!open) {
      return sendNew();
    }

    const repeated = open;
    const hasNewContents = repeated.number !== number;

    // The server has forgotten the result by now, so repeating could do it a second time.
    if (Date.now() - repeated.since >= RESULT_KEPT_FOR_MS) {
      return afterRepeat(repeated, { error: errorOf('unknown') }, hasNewContents);
    }

    return repeated.request.pipe(
      map((result): Outcome<Result> => ({ result })),
      catchError((error: unknown) => of<Outcome<Result>>({ error })),
      concatMap((outcome) => afterRepeat(repeated, outcome, hasNewContents)),
    );
  };

  return { contentsChanged, run: () => defer(run) };
}

/** Refused before the server looked at the number, so an earlier try may still be saved. */
export function saysNothingOfEarlierTry({ code, status }: ApiError): boolean {
  // `unexpected` isn't an answer of Runback itself. A wrong password is also 401, but it is one.
  const before = code === 'not_signed_in' || code === 'csrf_failed' || code === 'unexpected';

  return before || status === 429;
}

/** The answers about a try that is or may be saved; null for every other failure. */
export function earlierTryIn(
  error: unknown,
): { kind: 'savedWithoutAnswer' } | { kind: 'unknown' } | null {
  if (!(error instanceof ApiError)) {
    return null;
  }

  if (error.code === SAVED_CODE) {
    return { kind: 'savedWithoutAnswer' };
  }

  return error.code === UNKNOWN_CODE || error.code === NUMBER_USED_CODE
    ? { kind: 'unknown' }
    : null;
}

function errorOf(kind: 'savedWithoutAnswer' | 'unknown'): ApiError {
  return kind === 'savedWithoutAnswer'
    ? new ApiError(409, SAVED_CODE, 'Saved', 'Its answer is lost.')
    : new ApiError(409, UNKNOWN_CODE, 'Unknown', 'Nobody can say whether it was saved.');
}

/** Whether Try again may be offered for a change that failed this way. */
export function mayTryAgain(error: unknown): boolean {
  const unanswered = error instanceof ApiError && error.code === NO_ANSWER;

  return !unanswered || SERVER_KEEPS_REQUEST_NUMBERS;
}
