/**
 * What a long list holds, and what each answer of the server does to it.
 *
 * The loaded stretch is everything from the top of the list up to `cursor`, the place in the
 * server's order where the next part starts. That place is fixed: items come and go around it.
 *
 * - Shown: `shown`. What is on screen never changes places by itself.
 * - Held back: what the server has in the stretch and isn't on screen. It is counted as new and
 *   waits for Show them.
 * - Removed: what the stretch no longer holds. With more to load that can also mean that the item
 *   moved down, past the cursor. When the number of items down there grew, what is missing stays on
 *   screen, in `elsewhere`, until its part arrives or the whole list is loaded.
 *
 * - First part: is taken as it is. So is a look while nothing is shown.
 * - Next part: comes at the end, without what is on screen already.
 * - Routine look: asks for the whole stretch again, not only its first part. It brings the latest
 *   content, holds back what is new and takes out what is gone.
 * - Look after an own action: the same. `remove` took the items out before it, and what was on
 *   screen before and is back, after Undo, returns to its place.
 * - Too much new to ask for all of it: `top` holds only the start of the list. Nothing is taken
 *   out, and Show them starts again from there.
 * - Restart, for other filters: forgets everything.
 * - Coming back: the first part and then the next ones, until as many are shown as before.
 */

/** How the list endpoints of the API answer. */
export interface ListPart<Item> {
  items: Item[];
  next_cursor?: string | null;
  total?: number | null;
}

export interface LoadedStretch<Item> {
  /** On screen, in the order of the screen. */
  shown: Item[];
  /** What the server has in the stretch, in its order. */
  known: Item[];
  /** Where the next part starts; null once everything is loaded. */
  cursor: string | null;
  /** How many the server has past the cursor, where it says so. */
  after: number | null;
  /** On screen, but moved past the cursor. */
  elsewhere: ReadonlySet<string>;
  /**
   * The ids of everything that has been on screen, in the order of the screen. What left keeps its
   * place here: it returns there and is never counted as new.
   */
  places: readonly string[];
  /** Set while `known` is only the start of the list; it goes on at this cursor. */
  top: { cursor: string | null; total: number | null } | null;
}

/** The answer to a look at the whole stretch. */
export interface StretchAnswer<Item> {
  items: Item[];
  /** The cursor of the stretch, or null when nothing follows it any more. */
  cursor: string | null;
  total: number | null;
  /** False when there was too much to ask for all of it; `cursor` is then where `items` end. */
  whole: boolean;
}

type IdOf<Item> = (item: Item) => string;

export function takeFirstPart<Item>(
  part: ListPart<Item>,
  idOf: IdOf<Item>,
  places: readonly string[] = [],
): LoadedStretch<Item> {
  return {
    shown: part.items,
    known: part.items,
    cursor: part.next_cursor ?? null,
    after: countAfter(part.total ?? null, part.items),
    elsewhere: new Set(),
    places: keepPlaces(part.items.map(idOf), places),
    top: null,
  };
}

export function addNextPart<Item>(
  stretch: LoadedStretch<Item>,
  part: ListPart<Item>,
  idOf: IdOf<Item>,
): LoadedStretch<Item> {
  const { shown, known, after, elsewhere, places, top } = stretch;
  const shownIds = idsOf(shown, idOf);
  const knownIds = idsOf(known, idOf);
  const partIds = idsOf(part.items, idOf);

  const added = part.items.filter((item) => !shownIds.has(idOf(item)));
  const addedIds = idsOf(added, idOf);

  // What moved here out of the stretch since the last look was never counted as past the cursor.
  const leftBehind = part.items.filter((item) => !knownIds.has(idOf(item))).length;

  return {
    shown: [...shown, ...added],
    known: top ? known : [...known.filter((item) => !partIds.has(idOf(item))), ...part.items],
    cursor: part.next_cursor ?? null,
    after: after === null ? null : after - leftBehind,
    elsewhere: new Set([...elsewhere].filter((id) => !partIds.has(id))),
    places: [...places.filter((id) => !addedIds.has(id)), ...addedIds],
    top,
  };
}

export function lookAgain<Item>(
  stretch: LoadedStretch<Item>,
  answer: StretchAnswer<Item>,
  idOf: IdOf<Item>,
): LoadedStretch<Item> {
  const { shown, places } = stretch;
  const answered = idsOf(answer.items, idOf);
  const missing = shown.filter((item) => !answered.has(idOf(item)));
  const after = countAfter(answer.total, answer.items);

  const stays = (item: Item) => {
    if (!answer.whole) {
      return true;
    }

    const morePastCursor = after !== null && stretch.after !== null && after > stretch.after;

    return answer.cursor !== null && (stretch.elsewhere.has(idOf(item)) || morePastCursor);
  };
  const staying = missing.filter(stays);
  const latest = new Map([...staying, ...answer.items].map((item) => [idOf(item), item]));
  const next = {
    shown: places.flatMap((id) => latest.get(id) ?? []),
    known: answer.items,
    places,
  };

  if (!answer.whole) {
    const top = { cursor: answer.cursor, total: answer.total };

    return { ...stretch, ...next, top };
  }

  return { ...next, cursor: answer.cursor, after, elsewhere: idsOf(staying, idOf), top: null };
}

/** The stretch as the server has it. What moved past the cursor comes with its own part. */
export function showHeldBack<Item>(
  stretch: LoadedStretch<Item>,
  idOf: IdOf<Item>,
): LoadedStretch<Item> {
  const { known, top, places } = stretch;

  if (top) {
    const start = { items: known, next_cursor: top.cursor, total: top.total };

    return takeFirstPart(start, idOf, places);
  }

  return {
    ...stretch,
    shown: known,
    elsewhere: new Set(),
    places: keepPlaces(known.map(idOf), places),
  };
}

export function removeItems<Item>(
  stretch: LoadedStretch<Item>,
  removed: ReadonlySet<string>,
  idOf: IdOf<Item>,
): LoadedStretch<Item> {
  const { shown, known, after, elsewhere } = stretch;
  const stays = (item: Item) => !removed.has(idOf(item));
  const stillElsewhere = new Set([...elsewhere].filter((id) => !removed.has(id)));

  return {
    ...stretch,
    shown: shown.filter(stays),
    known: known.filter(stays),
    after: after === null ? null : after - (elsewhere.size - stillElsewhere.size),
    elsewhere: stillElsewhere,
  };
}

/** How many wait for Show them. */
export function countHeldBack<Item>(stretch: LoadedStretch<Item>, idOf: IdOf<Item>): number {
  const { shown, known, after, top } = stretch;
  const shownIds = idsOf(shown, idOf);
  const heldBack = known.filter((item) => !shownIds.has(idOf(item))).length;

  // Only the start is known, so the rest follows from the total.
  if (top && top.total !== null && after !== null) {
    return Math.max(heldBack, top.total - after - shown.length);
  }

  return heldBack;
}

/** The new order of the screen, with what isn't on it any more behind the item it stood behind. */
function keepPlaces(shownIds: string[], before: readonly string[]): string[] {
  const places = [...shownIds];
  const placed = new Set(shownIds);
  let index = 0;

  for (const id of before) {
    if (placed.has(id)) {
      index = places.indexOf(id) + 1;
    } else {
      places.splice(index, 0, id);
      index++;
    }
  }

  return places;
}

function countAfter(total: number | null, items: unknown[]): number | null {
  return total === null ? null : total - items.length;
}

function idsOf<Item>(items: Item[], idOf: IdOf<Item>): Set<string> {
  return new Set(items.map(idOf));
}
