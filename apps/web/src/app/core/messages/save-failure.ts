/** How a change can end when it isn't saved (S-3, S-4, S-19). */

import { mayTryAgain } from '../api/change';
import { ApiError, NO_ANSWER } from '../api/api-error';
import { NUMBER_USED_CODE, SAVED_CODE, UNKNOWN_CODE } from '../api/request-number';
import { ERROR_TEXT } from '../format/errors';

/** `saved`: it was saved, only its answer is lost. `unknown`: nobody can say whether it was. */
export type SaveFailureKind = 'notSaved' | 'changedElsewhere' | 'noAnswer' | 'saved' | 'unknown';

export interface SaveFailure {
  kind: SaveFailureKind;
  text: string;
  /** Try again may be offered. After S-4 the owner presses the button again instead. */
  canTryAgain: boolean;
  /** There is something for What went wrong. */
  hasDetails: boolean;
  /** Two groups of four, or null when the server gave none. */
  reference: string | null;
}

const CHANGED_ELSEWHERE_CODES: ReadonlySet<string> = new Set([
  'organisation_changed',
  'changed_elsewhere',
]);

/**
 * `what` starts the sentence, for example "The new name". `failed` is the whole sentence where the
 * boards give another one, such as "Nothing was carried over."
 */
export function failureOf(error: unknown, what: string, failed?: string): SaveFailure {
  if (error instanceof ApiError && error.code === NO_ANSWER) {
    return {
      kind: 'noAnswer',
      text: ERROR_TEXT.noAnswer,
      canTryAgain: mayTryAgain(error),
      hasDetails: false,
      reference: null,
    };
  }

  if (error instanceof ApiError && error.code === SAVED_CODE) {
    return withoutButton('saved', ERROR_TEXT.savedWithoutAnswer);
  }

  if (error instanceof ApiError && isUnknown(error)) {
    // The number is kept after these two, so the same request can go again.
    const canTryAgain = error.afterNoAnswer && error.status !== 401;

    return { ...withoutButton('unknown', ERROR_TEXT.unknownResult), canTryAgain };
  }

  if (error instanceof ApiError && CHANGED_ELSEWHERE_CODES.has(error.code)) {
    return withoutButton('changedElsewhere', ERROR_TEXT.changedElsewhere);
  }

  const id = error instanceof ApiError ? error.correlationId : null;

  return {
    kind: 'notSaved',
    text: failed ?? ERROR_TEXT.notSaved(what),
    canTryAgain: true,
    hasDetails: true,
    reference: id ? formatReference(id) : null,
  };
}

function isUnknown({ code, afterNoAnswer }: ApiError): boolean {
  // Refused on a later try: the one without an answer may have saved it.
  return code === UNKNOWN_CODE || code === NUMBER_USED_CODE || afterNoAnswer;
}

/** A sentence alone: there is nothing to repeat and nothing that went wrong to show. */
function withoutButton(kind: SaveFailureKind, text: string): SaveFailure {
  return { kind, text, canTryAgain: false, hasDetails: false, reference: null };
}

/** The last 8 characters in two groups of four: the one technical thing that is shown. */
export function formatReference(correlationId: string): string {
  const characters = correlationId.replaceAll('-', '').slice(-8);

  return `${characters.slice(0, 4)}-${characters.slice(4)}`;
}
