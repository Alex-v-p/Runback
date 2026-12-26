/** The shared errors S-1 to S-19, word for word as on board S07. */

import { SERVER_KEEPS_REQUEST_NUMBERS } from '../api/request-number';

export type SignOutCause = 'thirty-days' | 'ninety-days' | 'other-device' | 'unknown';

// The numbers of days come from the server (rule 141).
const SIGN_OUT_SENTENCES: Record<SignOutCause, (days?: number) => string> = {
  'thirty-days': (days = 30) => `You were signed out after ${days} days.`,
  'ninety-days': (days = 90) => `You were signed out after ${days} days.`,
  'other-device': () => 'You were signed out on another device.',
  unknown: () => 'You were signed out.',
};

export type CopiedThing = 'link' | 'path' | 'command' | 'details';

export const ERROR_TEXT = {
  /** S-1; `loadedAt` is a clock time such as `15:42`. */
  signOutAway: 'You’re still signed in, because Runback can’t be reached.',
  signOutFailed: 'You’re still signed in. Runback couldn’t sign you out.',
  // True also without request numbers: signing out a second time changes nothing.
  signOutNoAnswer: 'Runback didn’t answer in time. Try again; nothing is done twice.',
  unreachable: (loadedAt: string) =>
    `Runback can’t be reached. You’re looking at what was loaded at ${loadedAt}.`,
  /** S-2 */
  signedOut: (cause: SignOutCause, days?: number) =>
    `${SIGN_OUT_SENTENCES[cause](days)} You’ll continue exactly here, and what you typed is kept.`,
  /** S-3; `what` starts the sentence, for example "The new name". */
  notSaved: (what: string) => `${what} wasn’t saved.`,
  /** S-4 */
  changedElsewhere: 'This changed on another device. Nothing was saved over it.',
  /** S-4 in an open dialog, after the sentence above. */
  isNow: (value: string) => `It is ${value} now.`,
  /** S-5 */
  undoGone: (what: string, at?: string) =>
    `This can’t be undone any more, because ${what} was changed again${at ? ` at ${at}` : ''}.`,
  /** S-6 */
  nothingHere: 'This link leads to something Runback doesn’t know, or it was removed.',
  /** S-7 */
  pageFailed: 'This page couldn’t be loaded. Your files and everything you saved are fine.',
  /** S-7 under a heading that says the first sentence. */
  pageFailedRest: 'Your files and everything you saved are fine.',
  /** S-8 */
  partFailed: (part: string) => `${part} couldn’t be loaded.`,
  /** S-9; `things` for example "200 files". */
  nothingChanged: (things: string) => `Nothing was changed. Runback couldn’t save these ${things}.`,
  /** S-10; outside folders only the first sentence. */
  tooMany: (insideFolder: boolean) =>
    insideFolder
      ? '500 is the most at once. For a whole folder, use Fix game for this folder.'
      : '500 is the most at once.',
  /** S-11 */
  downloadAway: (name: string, place: string) =>
    `${name} can’t be downloaded, because ${place} can’t be reached.`,
  /** S-12 */
  // ASSUMPTION(copy-details): no board has words for "details", which is a plural.
  copyRefused: (thing: CopiedThing) =>
    thing === 'details' ? 'Couldn’t copy the details.' : `Couldn’t copy. Here is the ${thing}:`,
  /** S-13, the two cases. */
  nameTooLong: (length: string) => `Names can have 200 characters. This has ${length}.`,
  noteTooLong: (length: string) =>
    `Notes can have 10,000 characters. This has ${length}. Not saved until it is shorter.`,
  /** S-14 */
  storageFull: (what: string) =>
    `Runback’s own storage is full. ${what} wasn’t made. Your recordings and everything you saved are fine.`,
  /** S-15; `lastSeen` for example "22 December at 21:04". */
  placeAway: (place: string, lastSeen: string) =>
    `${place} can’t be reached. Last seen ${lastSeen}.`,
  /** S-15, still away after trying again. */
  stillAway: (place: string) =>
    `${place} still can’t be reached. Check that your NAS is on and connected.`,
  /** S-16 */
  notAllowed: (name: string) =>
    `Runback isn’t allowed to read ${name}. It is there, but the server gives no permission.`,
  /** S-17 */
  notHidden: (name: string) => `${name} wasn’t hidden.`,
  /** S-18 */
  folderGone: (folder: string, lastSeen: string) =>
    `This folder isn’t here any more. Runback last saw ${folder} on ${lastSeen}.`,
  /** S-19 */
  noAnswer: SERVER_KEEPS_REQUEST_NUMBERS
    ? 'Runback didn’t answer in time. Try again; nothing is done twice.'
    : 'Runback didn’t answer in time.',
  // ASSUMPTION(BE1-r8): no board has words for these two.
  savedWithoutAnswer: 'This was saved, but Runback’s answer got lost.',
  unknownResult: 'Runback can’t say whether this was saved. Reload the page to see.',
} as const;
