/**
 * What narrows a list: which choices go together, the words of its chips, and what is asked of the
 * API (board S05, rules 65 to 71 and 87).
 */

import { Filters, LengthFilter, ResolutionFilter, StateFilter } from '../../core/addresses/filters';
import type { components } from '../../core/api/generated/schema';

type ItemFilters = components['schemas']['ItemFilters'];

/** `kind` and `game` stand in the address beside the other filters. */
export interface ListFilters extends Filters {
  kind: string[];
  game: string[];
}

export const NO_FILTERS: ListFilters = {
  kind: [],
  game: [],
  year: [],
  from: null,
  to: null,
  length: [],
  resolution: [],
  source: [],
  state: [],
};

export const KIND_LABELS = {
  video: 'Videos',
  image: 'Images',
  pdf: 'PDFs',
  other: 'Other files',
} as const;

export const LENGTH_LABELS: Readonly<Record<LengthFilter, string>> = {
  'under-10m': 'Under 10 min',
  '10m-1h': '10 min to 1 h',
  '1h-3h': '1 to 3 h',
  'over-3h': 'Over 3 h',
  unknown: 'Length unknown',
};

export const RESOLUTION_LABELS: Readonly<Record<ResolutionFilter, string>> = {
  '720': 'Up to 720p',
  '1080': '1080p',
  '1440': '1440p and more',
};

// ASSUMPTION(BE11a): the API has no filter for a damaged ending, so that choice is not offered.
export const STATE_LABELS: Readonly<Partial<Record<StateFilter, string>>> = {
  ready: 'Ready',
  'not-ready': 'Not ready yet',
  'not-opened': 'Can’t be opened',
  away: 'Can’t be reached',
  hidden: 'Hidden by you',
};

/** Choices that lie next to each other in this order; "unknown" stands apart. */
const LENGTH_ORDER: readonly LengthFilter[] = ['under-10m', '10m-1h', '1h-3h', 'over-3h'];

const RESOLUTION_ORDER: readonly ResolutionFilter[] = ['720', '1080', '1440'];

export function toggleValue<Value>(values: Value[], value: Value): Value[] {
  return values.includes(value) ? values.filter((each) => each !== value) : [...values, value];
}

/** Choosing a year takes the range off; "Date unknown" stands beside either (rule 66). */
export function toggleYear(filters: ListFilters, year: string): ListFilters {
  const next = { ...filters, year: toggleValue(filters.year, year) };

  return year === 'unknown' || !next.year.includes(year) ? next : { ...next, from: null, to: null };
}

export function setRange(
  filters: ListFilters,
  from: string | null,
  to: string | null,
): ListFilters {
  const ranged = from !== null || to !== null;
  const year = ranged ? filters.year.filter((each) => each === 'unknown') : filters.year;

  return { ...filters, year, from, to };
}

/**
 * ASSUMPTION(BE11a): the API takes one lowest and one highest length and height, so only choices
 * next to each other add up. A choice apart from those takes them off.
 */
export function toggleLength(filters: ListFilters, value: LengthFilter): ListFilters {
  if (value === 'unknown') {
    return { ...filters, length: toggleValue(filters.length, value) };
  }

  const unknown = filters.length.filter((each) => each === 'unknown');
  const chosen = filters.length.filter((each) => each !== 'unknown');

  return { ...filters, length: [...nextTo(chosen, value, LENGTH_ORDER), ...unknown] };
}

export function toggleResolution(filters: ListFilters, value: ResolutionFilter): ListFilters {
  return { ...filters, resolution: nextTo(filters.resolution, value, RESOLUTION_ORDER) };
}

function nextTo<Value>(chosen: Value[], value: Value, order: readonly Value[]): Value[] {
  const next = order.filter((each) => toggleValue(chosen, value).includes(each));
  const places = next.map((each) => order.indexOf(each));
  const gap = places.some((place, index) => index > 0 && place !== places[index - 1] + 1);

  return gap ? [value] : next;
}

const DAY = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'UTC',
  day: 'numeric',
  month: 'short',
  year: 'numeric',
});

const DAY_WITHOUT_YEAR = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'UTC',
  day: 'numeric',
  month: 'short',
});

/** "1 Mar – 31 May 2023", "From 1 Mar 2023", one day "11 Oct 2025" (rule 68). */
export function formatRange(from: string | null, to: string | null): string {
  const write = (day: string) => DAY.format(new Date(day));

  if (from === null || to === null) {
    return from !== null ? `From ${write(from)}` : `Until ${write(to!)}`;
  }

  if (from === to) {
    return write(from);
  }

  const sameYear = from.slice(0, 4) === to.slice(0, 4);
  const start = sameYear ? DAY_WITHOUT_YEAR.format(new Date(from)) : write(from);

  return `${start} – ${write(to)}`;
}

export interface FilterNames {
  games?: ReadonlyMap<string, string>;
  sources?: ReadonlyMap<string, string>;
}

export interface FilterChip {
  key: string;
  words: string;
  /** The filters without this one. */
  without: ListFilters;
}

/** One chip for each filter that is on, in the order of the groups. A range is one chip. */
export function filterChips(filters: ListFilters, names: FilterNames = {}): FilterChip[] {
  const chips = <Group extends keyof ListFilters>(
    group: Group,
    words: (value: string) => string,
  ): FilterChip[] => {
    const values = filters[group] as string[];

    return values.map((value) => ({
      key: `${group}:${value}`,
      words: words(value),
      without: { ...filters, [group]: values.filter((each) => each !== value) },
    }));
  };

  const range =
    filters.from === null && filters.to === null
      ? []
      : [
          {
            key: 'range',
            words: formatRange(filters.from, filters.to),
            without: { ...filters, from: null, to: null },
          },
        ];

  return [
    ...chips('kind', (value) => KIND_LABELS[value as keyof typeof KIND_LABELS] ?? value),
    ...chips('game', (value) => names.games?.get(value) ?? value),
    ...range,
    ...chips('year', (value) => (value === 'unknown' ? 'Date unknown' : value)),
    ...chips('length', (value) => LENGTH_LABELS[value as LengthFilter]),
    ...chips('resolution', (value) => RESOLUTION_LABELS[value as ResolutionFilter]),
    ...chips('source', (value) => names.sources?.get(value) ?? value),
    ...chips('state', (value) => STATE_LABELS[value as StateFilter] ?? value),
  ];
}

/** What Clear all leaves: a page keeps what doesn't belong to the panel, and the words. */
export function clearedFilters(filters: ListFilters, keepKind = false): ListFilters {
  return keepKind ? { ...NO_FILTERS, kind: filters.kind } : NO_FILTERS;
}

const TEN_MINUTES_MS = 600_000;

const HOUR_MS = 3_600_000;

const LENGTH_BOUNDS: Readonly<Record<string, [number | null, number | null]>> = {
  'under-10m': [null, TEN_MINUTES_MS - 1],
  '10m-1h': [TEN_MINUTES_MS, HOUR_MS],
  '1h-3h': [HOUR_MS, 3 * HOUR_MS],
  'over-3h': [3 * HOUR_MS + 1, null],
};

/** By the shorter side of the picture. */
const HEIGHT_BOUNDS: Readonly<Record<ResolutionFilter, [number | null, number | null]>> = {
  '720': [null, 720],
  '1080': [721, 1200],
  '1440': [1201, null],
};

const AVAILABILITY: Readonly<
  Partial<Record<StateFilter, NonNullable<ItemFilters['availability']>>>
> = {
  ready: ['available'],
  'not-ready': ['not_checked', 'growing'],
  'not-opened': ['unreadable', 'no_access', 'missing'],
  away: ['offline'],
};

/** The query of the list calls. `sourceIds` gives the number of a source by its key. */
export function apiFilters(filters: ListFilters, sourceIds: ReadonlyMap<string, string>) {
  const lengths = filters.length.filter((each) => each !== 'unknown');
  const [minDuration, maxDuration] = bounds(lengths.map((each) => LENGTH_BOUNDS[each]));
  const [minHeight, maxHeight] = bounds(filters.resolution.map((each) => HEIGHT_BOUNDS[each]));

  return {
    media_kind: listOrNone(filters.kind),
    game_id: listOrNone(filters.game),
    year: listOrNone(filters.year.filter((each) => each !== 'unknown').map(Number)),
    year_unknown: filters.year.includes('unknown') || undefined,
    recorded_from: filters.from ?? undefined,
    recorded_to: filters.to ?? undefined,
    min_duration_ms: minDuration ?? undefined,
    max_duration_ms: maxDuration ?? undefined,
    duration_unknown: filters.length.includes('unknown') || undefined,
    min_height: minHeight ?? undefined,
    max_height: maxHeight ?? undefined,
    source_id: listOrNone(
      filters.source.flatMap((key) => (sourceIds.has(key) ? [sourceIds.get(key)!] : [])),
    ),
    availability: listOrNone(filters.state.flatMap((state) => AVAILABILITY[state] ?? [])),
    // ASSUMPTION(BE11a): the API looks either at hidden files or at shown ones, so this choice
    // narrows the other states instead of adding to them.
    hidden_only: filters.state.includes('hidden') || undefined,
  };
}

/** From the first of the chosen ranges to the last; they lie next to each other. */
function bounds(ranges: [number | null, number | null][]): [number | null, number | null] {
  if (ranges.length === 0) {
    return [null, null];
  }

  return [ranges[0][0], ranges.at(-1)![1]];
}

function listOrNone<Value>(values: Value[]): Value[] | undefined {
  return values.length > 0 ? values : undefined;
}
