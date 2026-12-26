/** The filters and their words in an address (rule 87). */

export interface Filters {
  year: string[];
  from: string | null;
  to: string | null;
  length: LengthFilter[];
  resolution: ResolutionFilter[];
  source: string[];
  state: StateFilter[];
}

const LENGTHS = ['under-10m', '10m-1h', '1h-3h', 'over-3h', 'unknown'] as const;

const RESOLUTIONS = ['720', '1080', '1440'] as const;

const STATE_FILTERS = ['ready', 'not-ready', 'damaged', 'not-opened', 'away', 'hidden'] as const;

export type LengthFilter = (typeof LENGTHS)[number];

export type ResolutionFilter = (typeof RESOLUTIONS)[number];

export type StateFilter = (typeof STATE_FILTERS)[number];

export type QueryValues = Record<string, string>;

/** Leaves out what is empty; several values are joined with a comma. */
export function queryOf(
  values: Record<string, string | number | boolean | readonly string[] | null | undefined>,
): QueryValues {
  const query: QueryValues = {};

  for (const [name, value] of Object.entries(values)) {
    const written = Array.isArray(value) ? value.join(',') : String(value ?? '');

    if (value !== false && written !== '') {
      query[name] = written;
    }
  }

  return query;
}

/** Reads the values of one name; words that are not known are dropped. */
export function listOf<Word extends string>(
  value: string | null | undefined,
  known?: readonly Word[],
): Word[] {
  const words = (value ?? '').split(',').filter(Boolean) as Word[];

  return known ? words.filter((word) => known.includes(word)) : words;
}

export function readFilters(query: Partial<Record<string, string>>): Filters {
  return {
    year: listOf(query['year']).filter((year) => year === 'unknown' || /^\d{4}$/.test(year)),
    from: dayOrNull(query['from']),
    to: dayOrNull(query['to']),
    length: listOf(query['length'], LENGTHS),
    resolution: listOf(query['resolution'], RESOLUTIONS),
    source: listOf(query['source']),
    state: listOf(query['state'], STATE_FILTERS),
  };
}

export function filterQuery(filters: Partial<Filters>): QueryValues {
  return queryOf({ ...filters });
}

function dayOrNull(value: string | undefined): string | null {
  return value !== undefined && /^\d{4}-\d{2}-\d{2}$/.test(value) ? value : null;
}
