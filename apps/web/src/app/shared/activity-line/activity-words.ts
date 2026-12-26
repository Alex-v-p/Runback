/** How a line of history reads: its day, who did it, its label and the words that were searched. */

import type { components } from '../../core/api/generated/schema';
import { formatClock, formatDate, formatDay } from '../../core/format/dates';
import type { StateTone } from '../../core/availability/states';
import type { IconName } from '../ui/icon-paths';

export type ActivityLineData = components['schemas']['ActivityEventOut'];

export interface ResultLabel {
  words: string;
  icon: IconName;
  tone: StateTone;
  /** A question, which waits for an answer. */
  dashed?: boolean;
}

export interface TextPiece {
  text: string;
  found: boolean;
}

/** A year or source that is away or closed; a later line says when it is back. */
const AWAY_ACTIONS: ReadonlySet<string> = new Set(['source.unavailable', 'dataset.unavailable']);

/** Runback asks and waits for the answer. */
const QUESTION_ACTIONS: ReadonlySet<string> = new Set(['scan.needs_confirmation']);

/** Words of one or two letters only fit the start of a word, as on the server. */
const SHORT_WORD = 2;

const DAY_IN_MS = 86_400_000;

const brusselsDay = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Europe/Brussels',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
});

const weekday = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/Brussels', weekday: 'long' });

/** `2026-12-23`, the day in Brussels. */
export function dayKey(instant: string | Date): string {
  return brusselsDay.format(new Date(instant));
}

/** The day `days` before this one, both as `2026-12-23`. */
export function daysBefore(day: string, days: number): string {
  return new Date(Date.parse(day) - days * DAY_IN_MS).toISOString().slice(0, 10);
}

/** "Today, Wednesday 23 December", "Monday 21 December", "Sunday 30 November 2025". */
export function dayHeading(instant: string, now: Date): string {
  const day = dayKey(instant);
  const today = dayKey(now);
  const written = `${weekday.format(new Date(instant))} ${formatDay(instant, now)}`;

  if (day === today) {
    return `Today, ${written}`;
  }

  return day === daysBefore(today, 1) ? `Yesterday, ${written}` : written;
}

export function whoWords(actor: ActivityLineData['actor_type']): string {
  switch (actor) {
    case 'owner':
      return 'You';
    case 'app':
      return 'Runback';
    case 'connector':
      return 'Connected app';
    case 'ai':
      return 'AI';
  }
}

/** A line has no label when it worked, or when a problem of then is solved. */
export function resultLabel(line: ActivityLineData, now: Date): ResultLabel | null {
  if (line.undone_by) {
    const { occurred_at: at } = line.undone_by;
    const when = dayKey(at) === dayKey(now) ? formatClock(at) : formatDate(at);

    return { words: `Undone at ${when}`, icon: 'undo', tone: 'muted' };
  }

  if (line.corrected_by_ids.length > 0) {
    return { words: 'Corrected later', icon: 'edit', tone: 'muted' };
  }

  switch (line.outcome) {
    case 'failed':
      return { words: 'Failed', icon: 'alert', tone: 'danger' };
    case 'cancelled':
      return { words: 'Cancelled', icon: 'x', tone: 'muted' };
    case 'rejected':
      // A refused sign-in is Runback's, and no "no" of the owner.
      return line.actor_type === 'owner'
        ? { words: 'You said no', icon: 'x', tone: 'muted' }
        : null;
    case 'pending':
      return line.answered_by ? null : waitingLabel(line.action);
    case 'succeeded':
      return line.has_failed_parts ? { words: 'Partly done', icon: 'alert', tone: 'warn' } : null;
  }
}

function waitingLabel(action: string): ResultLabel {
  if (AWAY_ACTIONS.has(action)) {
    return { words: 'Not solved yet', icon: 'offline', tone: 'warn' };
  }

  if (QUESTION_ACTIONS.has(action)) {
    return { words: 'Waiting for you', icon: 'question', tone: 'accent', dashed: true };
  }

  return { words: 'Still busy', icon: 'clock', tone: 'accent' };
}

/** The words that the server searches for in what was typed. */
export function searchWords(typed: string): string[] {
  return fold(typed)
    .split(/[^\p{L}\p{N}]+/u)
    .filter(Boolean);
}

/** Cuts a text where the searched words stand, without minding capitals and accents. */
export function highlight(text: string, words: readonly string[]): TextPiece[] {
  const folded = fold(text);
  const found = Array.from({ length: text.length }, () => false);

  for (const word of words) {
    for (let at = folded.indexOf(word); at !== -1; at = folded.indexOf(word, at + 1)) {
      const startsWord = at === 0 || !/[\p{L}\p{N}]/u.test(folded[at - 1]);

      if (word.length > SHORT_WORD || startsWord) {
        found.fill(true, at, at + word.length);
      }
    }
  }

  const pieces: TextPiece[] = [];

  for (let at = 0; at < text.length; at++) {
    const last = pieces.at(-1);

    if (last && last.found === found[at]) {
      last.text += text[at];
    } else {
      pieces.push({ text: text[at], found: found[at] });
    }
  }

  return pieces;
}

/** Lower case without accents, one character for each character, so that places stay the same. */
function fold(text: string): string {
  return text
    .split('')
    .map((letter) => letter.normalize('NFD')[0].toLowerCase()[0])
    .join('');
}
