/** Why an entry of a menu or a button is greyed, in fixed words (rules 41, 44 and 45). */

import type { StateKey } from './states';

export const UNREACHABLE_REASON = 'Runback can’t be reached';

export const GREYED_REASONS = {
  chooseGameFirst: 'Choose a game first',
  stillRecording: 'Still recording',
  alreadyBeingChecked: 'Already being checked',
  trying: 'Trying…',
  noPictures: 'No pictures yet',
  nothingToSelect: 'Nothing to select',
  alreadyInIt: 'It’s in this one',
} as const;

export interface PlayContext {
  runbackUnreachable?: boolean;
  /** Exactly the same file can be read from another folder. */
  readableElsewhere?: boolean;
  /** The year of a changed or missing file waits for confirmation. */
  yearToDecide?: number;
  /** A changed file that Runback has looked at again: the new file plays. */
  changeLookedAt?: boolean;
  /** A bookmark made in the version that was replaced. */
  earlierVersionBookmark?: boolean;
  /** Reading was interrupted this time, so opening the original is not possible either. */
  readInterrupted?: boolean;
}

/** Why Resume and the other play entries can't work, or `null` when they can. */
export function playBlockedReason(states: StateKey[], context: PlayContext = {}): string | null {
  return blockedReason('play', states, context);
}

/** The same for Download the original. */
export function downloadBlockedReason(
  states: StateKey[],
  context: PlayContext = {},
): string | null {
  return context.runbackUnreachable ? UNREACHABLE_REASON : blockedReason('file', states, context);
}

/** The same for Open the original, which also waits after an interrupted reading. */
export function openOriginalBlockedReason(
  states: StateKey[],
  context: PlayContext = {},
): string | null {
  const reason = downloadBlockedReason(states, context);

  if (reason === null && context.readInterrupted && states.includes('couldntBeRead')) {
    return 'Couldn’t be read this time';
  }

  return reason;
}

/** The first line of the table of rule 41 that fits. */
function blockedReason(
  entry: 'play' | 'file',
  states: StateKey[],
  context: PlayContext,
): string | null {
  const has = (state: StateKey) => states.includes(state);
  const away = !context.readableElsewhere;
  const playOnly = (reason: string) => (entry === 'play' ? reason : null);

  if (has('sourceRemoved')) {
    return 'Source no longer used';
  }

  if (has('leftOut')) {
    return 'Left out by you';
  }

  if (away && has('notAllowed')) {
    return 'Not allowed to read this file';
  }

  if (away && has('cantBeReached')) {
    return 'Can’t be reached now';
  }

  if (context.yearToDecide !== undefined && has('fileChanged')) {
    return `Decide about ${context.yearToDecide} first`;
  }

  if (away && context.yearToDecide !== undefined && has('noLongerInFolder')) {
    return 'Can’t be reached now';
  }

  if (away && has('noLongerInFolder')) {
    return 'No longer in its folder';
  }

  if ((away && has('notCheckedYet')) || (has('fileChanged') && !context.changeLookedAt)) {
    return 'Not checked yet';
  }

  if (context.earlierVersionBookmark) {
    return playOnly('This file changed');
  }

  if (has('stillRecording')) {
    return 'Still recording';
  }

  if (has('notReady')) {
    return playOnly('Not ready yet');
  }

  if (has('couldntBeRead')) {
    return playOnly('Couldn’t be read');
  }

  if (has('afterEnd')) {
    return playOnly('After the end of this version');
  }

  return has('inDamagedPart') ? playOnly('In a damaged part') : null;
}
