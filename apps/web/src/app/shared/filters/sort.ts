/** The sort menu (board S05, rule 70) and how an order is written in the address (rule 87). */

import type { SearchSort } from '../../core/addresses/addresses';
import type { components } from '../../core/api/generated/schema';
import type { MenuItem } from '../layers/menus';

/** `best` is Best match: an address without `sort`. */
export type SortKey = SearchSort | 'best';

export interface Sort {
  by: SortKey;
  /** The other direction than the usual one. */
  reversed: boolean;
}

// ASSUMPTION(BE11a): the API has no order by when something was watched, so a game page has no
// "Last watched".
export const API_SORT: Readonly<
  Record<SearchSort, NonNullable<components['schemas']['BrowseStateValues']['sort']>>
> = {
  name: 'name',
  recorded: 'recorded',
  length: 'duration',
  size: 'size',
  found: 'added',
};

/** The direction of the API: names rise, everything else falls, unless turned around. */
export function apiDirection({ by, reversed }: Sort): 'asc' | 'desc' {
  return (by === 'name') !== reversed ? 'asc' : 'desc';
}

export const SORT_LABELS: Readonly<Record<SortKey, string>> = {
  best: 'Best match',
  name: 'Name',
  recorded: 'Date recorded',
  length: 'Length',
  size: 'Size',
  found: 'Newly found',
};

const DIRECTION_LABELS: Readonly<Record<SearchSort, [usual: string, other: string]>> = {
  name: ['A to Z, 9 before 10', 'Z to A'],
  recorded: ['Newest first', 'Oldest first'],
  length: ['Longest first', 'Shortest first'],
  size: ['Largest first', 'Smallest first'],
  found: ['Newest first', 'Oldest first'],
};

export interface SortList {
  page: 'folder' | 'game' | 'search';
  hasWords?: boolean;
  hasVideos?: boolean;
  onlyFolders?: boolean;
}

export function sortKeys({ page, hasWords, hasVideos, onlyFolders }: SortList): SortKey[] {
  if (onlyFolders) {
    return ['name'];
  }

  const keys: (SortKey | false)[] = [
    page === 'search' && !!hasWords && 'best',
    'name',
    'recorded',
    !!hasVideos && 'length',
    page !== 'game' && 'size',
    'found',
  ];

  return keys.filter((key): key is SortKey => !!key);
}

export function sortMenu(list: SortList, sort: Sort): MenuItem[] {
  const keys: MenuItem[] = sortKeys(list).map((key) => ({
    id: key,
    label: SORT_LABELS[key],
    checked: key === sort.by,
  }));

  if (sort.by === 'best') {
    return keys;
  }

  const [usual, other] = DIRECTION_LABELS[sort.by];

  return [
    ...keys,
    'divider',
    { id: 'usual', label: usual, checked: !sort.reversed },
    { id: 'other', label: other, checked: sort.reversed },
  ];
}

/** What a choice in the menu makes of the order. */
export function chosenSort(sort: Sort, chosen: string): Sort {
  if (chosen === 'usual' || chosen === 'other') {
    return { ...sort, reversed: chosen === 'other' };
  }

  return { by: chosen as SortKey, reversed: false };
}

/** `name-desc`, `recorded-asc` and so on; anything else is the standard of the page. */
export function readSort(value: string | null | undefined, standard: SortKey): Sort {
  const [by, direction] = (value ?? '').split('-');
  const turned = by === 'name' ? 'desc' : 'asc';

  if (!(by in DIRECTION_LABELS) || (direction !== undefined && direction !== turned)) {
    return { by: standard, reversed: false };
  }

  return { by: by as SearchSort, reversed: direction !== undefined };
}
