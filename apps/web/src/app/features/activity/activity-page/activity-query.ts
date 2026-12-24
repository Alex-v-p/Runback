/** The words and filters of the address (rule 89), and what they ask the server for. */

import type { Params } from '@angular/router';

import type { ActivityQuery } from '../../../core/addresses/addresses';
import { listOf } from '../../../core/addresses/filters';
import type { QueryParams } from '../../../core/api/api-client';
import { dayKey, daysBefore } from '../../../shared/activity-line/activity-words';

export const KINDS = [
  ['games', 'Games'],
  ['playthroughs', 'Playthroughs'],
  ['dates-links', 'Dates, copies and links'],
  ['bookmarks-notes', 'Bookmarks, notes and pictures'],
  ['searches', 'Saved searches'],
  ['new-files', 'Answers to new files'],
  ['check-up', 'Answers in Check-up'],
  ['found-files', 'New, changed and moved files'],
  ['hidden', 'Hidden, left out and skipped'],
  ['sources', 'Sources'],
  ['preparing', 'Preparing files'],
  ['access', 'Sign-in, settings and backup'],
] as const;

export const RESULTS = [
  ['done', 'Done'],
  ['partly', 'Partly done'],
  ['failed', 'Failed'],
  ['cancelled', 'Cancelled'],
  ['refused', 'You said no'],
  ['waiting', 'Waiting'],
  ['undone', 'Undone or corrected'],
] as const;

export const PERIODS = [
  ['today', 'Today'],
  ['7d', 'Last 7 days'],
  ['30d', 'Last 30 days'],
] as const;

export const ACTORS = [
  ['you', 'You'],
  ['runback', 'Runback'],
] as const;

/** A day or a range; either end of a range may be left open. */
const RANGE = /^(\d{4}-\d{2}-\d{2})?\.\.(\d{4}-\d{2}-\d{2})?$/;

/** A search starts at this many letters. */
const SHORTEST_SEARCH = 2;

/** Reads the address; what it says and isn't known is left out. */
export function readQuery(params: Params): ActivityQuery {
  const query: ActivityQuery = {};
  const q = String(params['q'] ?? '').trim();
  const when = String(params['when'] ?? '');
  const who = ACTORS.find(([value]) => value === params['who'])?.[0];
  const kind = listOf(
    params['kind'],
    KINDS.map(([value]) => value),
  );
  const result = listOf(
    params['result'],
    RESULTS.map(([value]) => value),
  );

  if (q) {
    query.q = q;
  }

  if (PERIODS.some(([value]) => value === when) || (RANGE.test(when) && when !== '..')) {
    query.when = when;
  }

  if (kind.length > 0) {
    query.kind = kind;
  }

  if (params['about']) {
    query.about = String(params['about']);
  }

  if (who) {
    query.who = who;
  }

  if (result.length > 0) {
    query.result = result;
  }

  return query;
}

/** How many filters are on; the search words are none. */
export function filterCount({ when, kind, about, who, result }: ActivityQuery): number {
  return [when, kind, about, who, result].filter(Boolean).length;
}

/** Whether the words are long enough to narrow the list. */
export function searchedWords(query: ActivityQuery): string {
  const words = query.q ?? '';

  return words.length >= SHORTEST_SEARCH ? words : '';
}

export function rangeOf(when: string | undefined): { from: string; to: string } {
  const [, from = '', to = ''] = RANGE.exec(when ?? '') ?? [];

  return { from, to };
}

export function apiQuery(query: ActivityQuery, now: Date): QueryParams {
  const today = dayKey(now);
  let { from, to } = rangeOf(query.when);

  if (query.when === 'today') {
    from = today;
  } else if (query.when === '7d') {
    from = daysBefore(today, 6);
  } else if (query.when === '30d') {
    from = daysBefore(today, 29);
  }

  return {
    q: searchedWords(query) || null,
    from_date: from || null,
    to_date: to || null,
    kind: query.kind,
    result: query.result,
    actor: query.who && (query.who === 'you' ? 'owner' : 'app'),
    about: query.about,
  };
}
