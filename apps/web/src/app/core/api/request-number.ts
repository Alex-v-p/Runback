/**
 * The number that goes with every request that changes something (rule 380), so that a try that is
 * repeated is not done twice.
 */

import { HttpContextToken } from '@angular/common/http';

// ASSUMPTION(D44): the header's name. The server ignores it until it keeps results by number.
export const REQUEST_NUMBER_HEADER = 'X-Request-Number';

// ASSUMPTION(D44): while the server ignores the number, repeating a change that got no answer
// could do it twice, so it is neither offered nor done by itself.
export const SERVER_KEEPS_REQUEST_NUMBERS = false;

/** The number of a press; a change without one gets a new number. */
export const REQUEST_NUMBER = new HttpContextToken<string | null>(() => null);

/** A change that runs by itself, such as saving the place in a video, starts no new look. */
export const QUIET_CHANGE = new HttpContextToken<boolean>(() => false);

/** 128 random bits. `crypto.randomUUID` is missing on a page that is served over plain HTTP. */
export function newRequestNumber(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));

  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
}
