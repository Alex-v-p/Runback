/**
 * The number that goes with every request that changes something (rule 380), so that a try that is
 * repeated is not done twice.
 */

import { HttpContextToken } from '@angular/common/http';

export const REQUEST_NUMBER_HEADER = 'X-Request-Number';

/** The server answers a repeated number with what the first try did, so a repeat is safe. */
export const SERVER_KEEPS_REQUEST_NUMBERS = true;

/** How long the server keeps a result; a repeat after that would be done again. */
export const RESULT_KEPT_FOR_MS = 15 * 60_000;

/** The change was made, but its answer is lost. */
export const SAVED_CODE = 'request_saved';

/** Nobody can say any more whether the change was made. */
export const UNKNOWN_CODE = 'request_result_unknown';

/** Also unknown: the number was sent before with other contents, or by another sign-in. */
export const NUMBER_USED_CODE = 'request_number_used';

/** The number of a press; a change without one gets a new number. */
export const REQUEST_NUMBER = new HttpContextToken<string | null>(() => null);

/** A change that runs by itself, such as saving the place in a video, starts no new look. */
export const QUIET_CHANGE = new HttpContextToken<boolean>(() => false);

/**
 * A save the owner didn't press, such as a note or the place in a video. Refused for lack of a
 * session, it doesn't bring a closed "Sign in again" back.
 */
export const RUNS_BY_ITSELF = new HttpContextToken<boolean>(() => false);

/** 128 random bits. `crypto.randomUUID` is missing on a page that is served over plain HTTP. */
export function newRequestNumber(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));

  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
}
