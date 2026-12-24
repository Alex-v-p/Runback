/**
 * The address of every page (rules 84 to 91). Pages link and navigate through these builders only,
 * so a path or parameter is written in one place.
 */

import { Filters, QueryValues, filterQuery, queryOf } from './filters';

/** Ready for `[routerLink]`, `[queryParams]` and `[fragment]`, or for `Router.createUrlTree`. */
export interface Address {
  commands: string[];
  queryParams: QueryValues;
  fragment?: string;
}

/** Where a search looks; without one, the whole library. */
export type SearchPlace =
  | { kind: 'game'; gameId: string }
  | { kind: 'source'; sourceKey: string }
  | { kind: 'folder'; sourceKey: string; path: string };

export type SearchSort = 'name' | 'recorded' | 'length' | 'size' | 'found';

export interface SearchQuery {
  q?: string;
  place?: SearchPlace;
  kind?: string[];
  game?: string[];
  filters?: Partial<Filters>;
  /** Without it: Best match, or Name when there are no words. */
  sort?: { by: SearchSort; reversed?: boolean };
  saved?: string;
  edit?: boolean;
}

export interface ActivityQuery {
  q?: string;
  /** `today`, `7d`, `30d` or `2026-12-14..2026-12-20`. */
  when?: string;
  kind?: string[];
  about?: string;
  who?: 'you' | 'runback';
  result?: string[];
}

export interface GameQuery {
  group?: 'playthrough';
  kind?: string[];
  filters?: Partial<Filters>;
  item?: string;
}

export interface FolderQuery {
  q?: string;
  kind?: string[];
  game?: string[];
  filters?: Partial<Filters>;
  includeSubfolders?: boolean;
  file?: string;
}

export interface SavedQuery {
  tab?: 'searches' | 'pictures';
  q?: string;
  game?: string[];
  kind?: string[];
  show?: string[];
  recording?: string;
  picture?: string;
}

export interface CheckUpQuery {
  group?: string;
  game?: string;
  question?: string;
  suggestion?: 'with' | 'without';
  /** The standard, Suggested game, is left out. */
  sort?: 'name' | 'folder' | 'longest' | 'newest';
}

export interface WatchQuery {
  positionMs?: number;
  /** The version. */
  file?: string;
  tab?: 'moments' | 'skim' | 'notes' | 'details';
}

export interface ViewQuery {
  page?: number;
  /** The words in Find. */
  q?: string;
  set?: 'folder' | 'game' | 'name';
}

export const addresses = {
  home: () => address([]),
  newRecordings: () => address(['new']),

  games: (query: { q?: string; year?: string[]; source?: string[] } = {}) =>
    address(['games'], queryOf(query)),
  noGame: () => address(['games', 'none']),
  gameRules: () => address(['games', 'rules']),

  game: (gameId: string, { filters, ...query }: GameQuery = {}) =>
    address(['games', gameId], { ...queryOf(query), ...filterQuery(filters ?? {}) }),

  playthrough: (
    gameId: string,
    playthroughId: string,
    { item, toNote }: { item?: string; toNote?: boolean } = {},
  ): Address => ({
    ...address(['games', gameId, 'playthroughs', playthroughId], queryOf({ item })),
    ...(toNote ? { fragment: 'note' } : {}),
  }),

  organise: (gameId: string, query: { playthrough?: string; ticked?: 'all' } = {}) =>
    address(['games', gameId, 'organise'], queryOf(query)),

  folders: () => address(['folders']),

  /** `path` is the folder's path inside the source, with `/` between names. */
  folder: (
    sourceKey: string,
    path = '',
    { filters, includeSubfolders, ...query }: FolderQuery = {},
  ) =>
    address(['folders', sourceKey, ...path.split('/').filter(Boolean)], {
      ...queryOf({ ...query, sub: includeSubfolders ? 1 : null }),
      ...filterQuery(filters ?? {}),
    }),

  search: (query: SearchQuery = {}) => address(['search'], searchParams(query)),

  saved: (query: SavedQuery = {}) => address(['saved'], queryOf({ ...query })),

  checkUp: (query: CheckUpQuery = {}) => address(['check-up'], queryOf({ ...query })),

  watch: (recordingId: string, { positionMs, file, tab }: WatchQuery = {}) =>
    address(['watch', recordingId], queryOf({ t: positionMs, file, tab })),

  view: (fileId: string, query: ViewQuery = {}) => address(['view', fileId], queryOf({ ...query })),

  activity: (query: ActivityQuery = {}) => address(['activity'], queryOf({ ...query })),
  activityEntry: (entryId: string, query: ActivityQuery = {}) =>
    address(['activity', entryId], queryOf({ ...query })),

  settings: () => address(['settings']),

  /** `year` is a year or `other`, for the rows Other and All. */
  sources: (sourceKey?: string, year?: number | 'other') => {
    const rest = sourceKey === undefined ? [] : [sourceKey];

    if (sourceKey !== undefined && year !== undefined) {
      rest.push(String(year));
    }

    return address(['settings', 'sources', ...rest]);
  },

  filesThatNeedALook: (section?: 'missing' | 'recording'): Address => ({
    ...address(['settings', 'sources', 'files']),
    ...(section ? { fragment: section } : {}),
  }),

  account: () => address(['settings', 'account']),
  backup: () => address(['settings', 'backup']),

  setup: (step?: 'folders' | 'check' | 'demo') => address(step ? ['setup', step] : ['setup']),

  signIn: () => address(['sign-in']),
  passwordReset: () => address(['reset']),
};

/** A history panel over the page below it (rule 90). `about` is for example `file:<number>`. */
export function withHistory(page: Address, about: string, entry?: string): Address {
  return {
    ...page,
    queryParams: { ...page.queryParams, ...queryOf({ history: about, entry }) },
  };
}

/** The value of `in` (rule 88). */
export function placeValue(place: SearchPlace): string {
  switch (place.kind) {
    case 'game':
      return `game:${place.gameId}`;
    case 'source':
      return `source:${place.sourceKey}`;
    case 'folder':
      return `folder:${place.sourceKey}/${place.path}`;
  }
}

export function readPlace(value: string | null | undefined): SearchPlace | null {
  const [kind, ...restParts] = (value ?? '').split(':');
  const rest = restParts.join(':');

  if (rest === '') {
    return null;
  }

  if (kind === 'game') {
    return { kind, gameId: rest };
  }

  if (kind === 'source') {
    return { kind, sourceKey: rest };
  }

  if (kind === 'folder' && rest.includes('/')) {
    const slash = rest.indexOf('/');

    return { kind, sourceKey: rest.slice(0, slash), path: rest.slice(slash + 1) };
  }

  return null;
}

function searchParams({ place, filters, sort, saved, edit, ...query }: SearchQuery): QueryValues {
  // A saved search that nothing was changed in is its number alone (rule 87).
  if (saved !== undefined && !edit) {
    return { saved };
  }

  return {
    ...queryOf({
      ...query,
      in: place ? placeValue(place) : null,
      sort: sort ? sortValue(sort.by, sort.reversed ?? false) : null,
      saved,
      edit: edit ? 1 : null,
    }),
    ...filterQuery(filters ?? {}),
  };
}

/** Name runs from A to Z, the others from most to least; the suffix turns it round. */
function sortValue(by: SearchSort, reversed: boolean): string {
  if (!reversed) {
    return by;
  }

  return by === 'name' ? 'name-desc' : `${by}-asc`;
}

function address(segments: string[], queryParams: QueryValues = {}): Address {
  return { commands: ['/', ...segments], queryParams };
}
