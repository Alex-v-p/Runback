/** The words of a card or row, which follow the place it stands in (rules 179 to 181). */

import { RecordedDate, formatRecorded, formatWatched } from '../../core/format/dates';
import { formatTimeLeft } from '../../core/format/durations';
import { formatGameAndName } from '../../core/format/names';

/**
 * `library`: across the library. `home`: Home, where the title also has the playthrough. `group`:
 * inside a game or a playthrough. `recent`: Recently opened, which has no folder line. `folder`: a
 * folder as a grid.
 */
export type WordsPlace = 'library' | 'home' | 'group' | 'recent' | 'folder';

export interface RecordingFacts {
  name: string;
  game?: string | null;
  playthrough?: string | null;
  lengthMs: number | null;
  /** The saved place; 0 or absent when it wasn't started. */
  positionMs?: number | null;
  watched?: boolean;
  recorded?: RecordedDate | null;
  lastWatchedAt?: string | null;
}

export interface CardWords {
  title: string;
  lines: string[];
}

export interface WordsOptions {
  /** A list without a folder line names the playthrough. */
  withoutFolderLine?: boolean;
  /** Only on Pick up where you left off and on a game page in the order Last watched. */
  showWatched?: boolean;
  /** The big card has it on the same line. */
  oneLine?: boolean;
  /** The small cards of the phone have each part on a line of its own. */
  stacked?: boolean;
  now?: Date;
}

export function recordingWords(
  facts: RecordingFacts,
  place: WordsPlace,
  { withoutFolderLine, showWatched, oneLine, stacked, now = new Date() }: WordsOptions = {},
): CardWords {
  if (place === 'folder') {
    return { title: facts.name, lines: [formatRecorded(facts.recorded ?? null, 'short')] };
  }

  if (place === 'recent') {
    const about = [facts.game, facts.playthrough, progressWords(facts)].filter(Boolean).join(', ');

    return { title: facts.name, lines: about ? [about] : [] };
  }

  const fileIsTitle = place === 'group' || !facts.game;
  const withPlaythrough = [facts.game, place === 'home' ? facts.playthrough : null];
  const title = fileIsTitle ? facts.name : withPlaythrough.filter(Boolean).join(', ');

  const second = [
    place === 'group' ? formatRecorded(facts.recorded ?? null) : null,
    withoutFolderLine ? facts.playthrough : null,
    fileIsTitle ? null : facts.name,
    progressWords(facts),
  ];
  const watched =
    showWatched && facts.lastWatchedAt ? formatWatched(facts.lastWatchedAt, now) : null;

  const parts = [...second, watched].filter((part): part is string => !!part);

  if (stacked) {
    return { title, lines: parts };
  }

  const lines = oneLine ? [parts.join(', ')] : [second.filter(Boolean).join(', '), watched ?? ''];

  return { title, lines: lines.filter(Boolean) };
}

/** "Terraria, Session 10.mp4" under the name of a bookmark. */
export function bookmarkWords(name: string, game: string | null, file: string): CardWords {
  return { title: name, lines: [formatGameAndName(game, file)] };
}

/** A picture, PDF or other file: "Terraria, Run B, page 2". */
export function fileWords(
  name: string,
  {
    game,
    playthrough,
    about,
  }: { game?: string | null; playthrough?: string | null; about: string },
): CardWords {
  return { title: name, lines: [[game, playthrough, about].filter(Boolean).join(', ')] };
}

/** The share of the blue line, from 0 to 1. */
export function watchedShare({ positionMs, lengthMs, watched }: RecordingFacts): number {
  if (watched) {
    return 1;
  }

  return positionMs && lengthMs ? Math.min(1, positionMs / lengthMs) : 0;
}

/** "58 min left" or "watched"; nothing for one that wasn't started. */
function progressWords({ positionMs, lengthMs, watched }: RecordingFacts): string | null {
  if (watched) {
    return 'watched';
  }

  return positionMs && lengthMs ? formatTimeLeft(lengthMs - positionMs) : null;
}
