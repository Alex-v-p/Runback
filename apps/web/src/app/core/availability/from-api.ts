/**
 * The one place that turns what the API says about a file into states.
 *
 * ASSUMPTION(BE2): the API does not yet give the states in the design's words or order. It never
 * says "source no longer used", "perhaps moved here" or what a year or folder is waiting for.
 */

import type { components } from '../api/generated/schema';
import { FILE_STATE_ORDER, StateKey, inOrder } from './states';

type LibraryItem = components['schemas']['LibraryItem'];

type FileDetails = components['schemas']['FileDetails'];

type VideoDetails = components['schemas']['VideoDetails'];

export interface FileFacts {
  availability?: LibraryItem['availability'] | FileDetails['availability'];
  contentState?: LibraryItem['content_state'] | FileDetails['state'] | VideoDetails['state'];
  mediaKind?: LibraryItem['media_kind'];
  hidden?: boolean;
}

/** All states of one file, the one that shows first. An empty list means nothing is wrong. */
export function fileStates(facts: FileFacts): StateKey[] {
  const states: (StateKey | null)[] = [
    facts.availability === undefined ? null : availabilityState(facts.availability),
    contentStateOf(facts),
    facts.hidden ? 'hidden' : null,
  ];

  return inOrder(
    states.filter((state): state is StateKey => state !== null),
    FILE_STATE_ORDER,
  );
}

function availabilityState(availability: NonNullable<FileFacts['availability']>): StateKey | null {
  switch (availability) {
    case 'available':
      return null;
    case 'offline':
      return 'cantBeReached';
    case 'no_access':
    case 'denied':
      return 'notAllowed';
    case 'excluded':
      return 'leftOut';
    case 'unreadable':
      return 'couldntBeRead';
    case 'not_checked':
    case 'unknown':
      return 'notCheckedYet';
    case 'growing':
      return 'stillRecording';
    case 'missing':
      return 'noLongerInFolder';
    case 'changed':
      return 'fileChanged';
  }
}

function contentStateOf({ contentState, mediaKind }: FileFacts): StateKey | null {
  switch (contentState) {
    case 'pending':
    case 'waiting':
      return 'notReady';
    case 'failed':
    case 'unreadable':
    case 'damaged':
      return 'couldntBeRead';
    case 'partial':
      return 'damagedEnding';
    case 'locked':
      return 'locked';
    case 'unsupported':
      return 'cantOpenHere';
    case 'unparsed':
      // A picture that is too large opens with its own line and never has this label.
      return mediaKind === 'image' ? null : 'couldntBeRead';
    default:
      return null;
  }
}
