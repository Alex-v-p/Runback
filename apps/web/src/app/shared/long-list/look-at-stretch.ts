import { Observable, map, of, switchMap } from 'rxjs';

import type { ListPart, StretchAnswer } from './loaded-stretch';

/** The API gives at most this many at once. */
const LARGEST_PART = 200;

const SMALLEST_PART = 60;

/** More than this many new ones are not all asked for; Show them then starts at the top. */
const NEW_AT_MOST = 200;

export interface StretchQuestion<Item> {
  fetch: (cursor: string | null, limit: number) => Observable<ListPart<Item>>;
  idOf: (item: Item) => string;
  /** Where the loaded stretch ends; null for the end of the list. */
  cursor: string | null;
  shownCount: number;
  /** How many the stretch held at the last look, new ones included. */
  knownCount: number;
}

/**
 * Asks for everything from the top of a list up to the cursor. No call of the API stops at a cursor,
 * so this asks which item comes first after it, and goes on until that one.
 */
export function lookAtStretch<Item>(
  question: StretchQuestion<Item>,
): Observable<StretchAnswer<Item>> {
  const { fetch, idOf, cursor, shownCount, knownCount } = question;
  const atMost = shownCount + NEW_AT_MOST;

  function goOn(
    from: string | null,
    before: Item[],
    firstAfter: string | null,
    firstTotal: number | null = null,
  ): Observable<StretchAnswer<Item>> {
    const expected = knownCount + 1 - before.length;
    // Past what is expected there is a lot that is new.
    const wanted = expected > 0 ? expected : atMost - before.length;
    const limit = Math.min(LARGEST_PART, Math.max(SMALLEST_PART, wanted));

    return fetch(from, limit).pipe(
      switchMap((part) => {
        const end = part.items.findIndex((item) => idOf(item) === firstAfter);
        const found = end < 0 ? part.items : part.items.slice(0, end);
        const items = withoutRepeats([...before, ...found], idOf);
        const next = part.next_cursor ?? null;
        // Only the part from the top says it.
        const total = from === null ? (part.total ?? null) : firstTotal;

        if (end >= 0) {
          return of({ items, cursor, total, whole: true });
        }

        if (next === null) {
          // An end that isn't found has changed places since it was asked for.
          return firstAfter === null
            ? of({ items, cursor: null, total, whole: true })
            : lookAtStretch(question);
        }

        return items.length >= atMost
          ? of({ items, cursor: next, total, whole: false })
          : goOn(next, items, firstAfter, total);
      }),
    );
  }

  const firstAfter = cursor === null ? of(null) : firstIdAfter(question, cursor);

  return firstAfter.pipe(switchMap((id) => goOn(null, [], id)));
}

/** Null when nothing follows any more. */
function firstIdAfter<Item>(
  { fetch, idOf }: StretchQuestion<Item>,
  cursor: string,
): Observable<string | null> {
  return fetch(cursor, 1).pipe(map((part) => (part.items.length > 0 ? idOf(part.items[0]) : null)));
}

/** An item that moves down between two requests is in both answers; its later place is the new one. */
function withoutRepeats<Item>(items: Item[], idOf: (item: Item) => string): Item[] {
  const lastPlace = new Map(items.map((item, index) => [idOf(item), index]));

  return items.filter((item, index) => lastPlace.get(idOf(item)) === index);
}
