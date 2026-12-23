/** What Carry over brings along, and the words for it (board S09, rules 93 to 99). */

import { RecordedDate, formatRecorded } from '../../core/format/dates';
import { formatPosition } from '../../core/format/durations';
import { formatCounted } from '../../core/format/numbers';
import type { components } from '../../core/api/generated/schema';

/** Only what exists on the earlier version. */
export interface CarryOverFacts {
  kind: 'video' | 'image' | 'pdf' | 'other';
  /** `carried` is fewer than `of` when the new version has one of its own. */
  bookmarks?: { carried: number; of: number };
  notes?: number;
  placeMs?: number | null;
  /** A date the owner set or confirmed. */
  recorded?: { date: RecordedDate; confirmed: boolean };
  /** A game the owner set for this one file or recording. */
  game?: { title: string; confirmed: boolean };
  linkedFiles?: number;
  otherVersions?: number;
  savedToBookmarks?: boolean;
  alreadyHere?: { bookmarks: number; placeMs?: number | null };
}

export interface CarryOverRow {
  label: string;
  value: string;
}

const INTRO: Readonly<Record<CarryOverFacts['kind'], string>> = {
  video: 'the same recording, for example a new encode',
  image: 'the same picture, for example a larger one',
  pdf: 'the same document, for example a corrected one',
  other: 'the same file, for example saved again',
};

export function carryOverIntro(kind: CarryOverFacts['kind']): string {
  return `Do this when it is ${INTRO[kind]}.`;
}

/** A line only for what exists, in this order. No line can be unticked. */
export function carryOverRows(facts: CarryOverFacts): CarryOverRow[] {
  const { bookmarks, notes, placeMs, recorded, game, linkedFiles, otherVersions } = facts;
  const rows: [string, string | false | undefined][] = [
    [
      'Bookmarks',
      !!bookmarks?.of &&
        (bookmarks.carried === bookmarks.of
          ? String(bookmarks.of)
          : `${bookmarks.carried} of ${bookmarks.of}`),
    ],
    [facts.kind === 'video' ? 'Your note about the recording' : 'Your note', !!notes && `${notes}`],
    ['Your place', !!placeMs && formatPosition(placeMs)],
    [
      'Recorded',
      !!recorded &&
        `${formatRecorded({ ...recorded.date, origin: 'owner' })}, ${by(recorded.confirmed)}`,
    ],
    ['Game', !!game && `${game.title}, ${by(game.confirmed)}`],
    ['Linked files', !!linkedFiles && `${linkedFiles}`],
    ['Other versions', !!otherVersions && `${otherVersions}`],
    ['Saved to bookmarks', !!facts.savedToBookmarks && 'Yes'],
    ['Already here', !!facts.alreadyHere && alreadyHere(facts.alreadyHere)],
  ];

  return rows.flatMap(([label, value]) => (value ? [{ label, value }] : []));
}

/**
 * What did come along, going by the answer. The answer counts bookmarks, notes and the place; a
 * bookmark on the whole file is one of its bookmarks.
 */
export function carriedFacts(
  expected: CarryOverFacts,
  answer: components['schemas']['CarryOver'],
): CarryOverFacts {
  const wholeFileStayed = answer.left_behind.some(
    (left) => left.kind === 'bookmark' && left.position_ms == null && left.page_number == null,
  );
  const savedToBookmarks = !!expected.savedToBookmarks && !wholeFileStayed;
  const carried = Math.max(answer.bookmarks - (savedToBookmarks ? 1 : 0), 0);

  return {
    ...expected,
    savedToBookmarks,
    bookmarks: { carried, of: expected.bookmarks?.of ?? carried },
    notes: answer.notes,
    placeMs: answer.position ? expected.placeMs : null,
  };
}

/** "Carried over 4 bookmarks, 1 note, your place, the date and 2 linked files". */
export function carriedMessage(facts: CarryOverFacts): string {
  const { bookmarks, notes, linkedFiles, otherVersions } = facts;
  const whole = facts.kind === 'video' ? 'recording' : 'file';

  const things = [
    bookmarks?.carried ? formatCounted(bookmarks.carried, 'bookmark') : null,
    notes ? formatCounted(notes, 'note') : null,
    facts.placeMs ? 'your place' : null,
    facts.recorded ? 'the date' : null,
    facts.game ? 'the game' : null,
    linkedFiles ? formatCounted(linkedFiles, 'linked file') : null,
    otherVersions ? formatCounted(otherVersions, 'other version') : null,
    facts.savedToBookmarks ? `your bookmark on the whole ${whole}` : null,
  ].filter((thing): thing is string => !!thing);

  const last = things.pop() ?? '';

  return `Carried over ${things.length > 0 ? `${things.join(', ')} and ` : ''}${last}`;
}

function by(confirmed: boolean): string {
  return confirmed ? 'confirmed by you' : 'set by you';
}

function alreadyHere({ bookmarks, placeMs }: NonNullable<CarryOverFacts['alreadyHere']>): string {
  return [
    bookmarks ? formatCounted(bookmarks, 'bookmark') : null,
    placeMs ? `your place at ${formatPosition(placeMs)}` : null,
  ]
    .filter(Boolean)
    .join(', ');
}
