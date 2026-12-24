/** What the Details panel shows of one recording or file (board G19, criterion 57). */

import type { Address } from '../../core/addresses/addresses';
import type { StateKey } from '../../core/availability/states';
import { RecordedDate, formatRecorded } from '../../core/format/dates';
import { formatPosition } from '../../core/format/durations';
import { formatSize } from '../../core/format/numbers';
import type { MenuItem } from '../layers/menus';
import type { MediaKind } from '../library/still';

/** Where the game of a file comes from, as Details says it. */
export type GameFrom = 'folder-name' | 'confirmed' | 'set' | { reason: string };

export interface DetailsSubject {
  id: string;
  name: string;
  kind: MediaKind;
  /** All that apply, the one label first. */
  states: StateKey[];
  stillSrc: string;
  /** Of a video, for its skim pictures. */
  contentId?: string | null;
  lengthMs?: number | null;
  sizeBytes: number | null;
  /** The shorter side, as in "1080p". */
  height?: number | null;
  frameRate?: number | null;
  watched?: boolean;
  /** Where it was left; null when it wasn't started or was finished. */
  resumeAtMs?: number | null;
  recorded?: RecordedDate | null;
  /** The owner accepted a date Runback had found, rather than set another. */
  recordedConfirmed?: boolean;
  playthrough?: string | null;
  game?: { title: string; from: GameFrom } | null;
  folder: { source: string; path: string; link: Address };
  // ASSUMPTION(BE10b): no call says yet that a file is bookmarked.
  bookmarked?: boolean;
  menu: MenuItem[];
}

/** "5.71 GB, 1080p, 30 frames per second, watched". */
export function factsLine({ sizeBytes, height, frameRate, watched }: DetailsSubject): string {
  return [
    sizeBytes === null ? null : formatSize(sizeBytes),
    height ? `${height}p` : null,
    frameRate ? `${Math.round(frameRate)} frames per second` : null,
    watched ? 'watched' : null,
  ]
    .filter(Boolean)
    .join(', ');
}

export function playLabel({ resumeAtMs, watched }: DetailsSubject): string {
  if (resumeAtMs) {
    return `Resume at ${formatPosition(resumeAtMs)}`;
  }

  return watched ? 'Play again' : 'Play';
}

export function gameLine({ title, from }: NonNullable<DetailsSubject['game']>): string {
  switch (from) {
    case 'folder-name':
      return `${title}, from the folder name`;
    case 'confirmed':
      return `${title}, confirmed by you`;
    case 'set':
      return `${title}, set by you`;
    default:
      return `${title}, ${from.reason}`;
  }
}

/** Where the date comes from: the owner, or the clue Runback read it from ("Probably"). */
export function recordedLine(recorded: RecordedDate | null, confirmed = false): string {
  const written = formatRecorded(recorded);

  switch (recorded?.origin) {
    case 'owner':
      return `${written}, ${confirmed ? 'confirmed' : 'set'} by you`;
    case 'file_name':
      return `${written}, from the file name`;
    case 'year_folder':
      return `${written}, from the year folder`;
    default:
      return written;
  }
}
