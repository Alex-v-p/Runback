/** How a change can end when it isn't saved (S-3, S-4, S-19). */

import { mayTryAgain } from '../api/change';
import { ApiError, NO_ANSWER } from '../api/api-error';
import { ERROR_TEXT } from '../format/errors';

export type SaveFailureKind = 'notSaved' | 'changedElsewhere' | 'noAnswer';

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

// ASSUMPTION(D67): the API has no general version check yet; this is the code of the one it has.
const CHANGED_ELSEWHERE_CODES: ReadonlySet<string> = new Set(['organisation_changed']);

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

  if (error instanceof ApiError && CHANGED_ELSEWHERE_CODES.has(error.code)) {
    return {
      kind: 'changedElsewhere',
      text: ERROR_TEXT.changedElsewhere,
      canTryAgain: false,
      hasDetails: false,
      reference: null,
    };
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

/** The last 8 characters in two groups of four: the one technical thing that is shown. */
export function formatReference(correlationId: string): string {
  const characters = correlationId.replaceAll('-', '').slice(-8);

  return `${characters.slice(0, 4)}-${characters.slice(4)}`;
}
