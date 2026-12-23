/** A list that is looked up again never moves by itself (rule 382). */

import { Signal, computed, linkedSignal } from '@angular/core';
import { Observable } from 'rxjs';

import { Load, createLoad } from '../api/load';
import { countNewItems } from './new-items';

export interface HeldList<Item> {
  /** The first load and its phases; its value is the latest answer, new items included. */
  readonly load: Load<Item[]>;

  /** What is on screen. */
  readonly items: Signal<Item[]>;

  /** For "4 new files." */
  readonly newCount: Signal<number>;

  showNew(): void;
}

/** Call in an injection context. */
export function createHeldList<Item extends {}>(
  request: () => Observable<Item[]>,
  idOf: (item: Item) => string,
): HeldList<Item> {
  const load = createLoad(request);
  const everShown = new Set<string>();

  const items = linkedSignal<Item[] | undefined, Item[]>({
    source: load.value,
    computation: (fresh, previous) => {
      if (!fresh) {
        everShown.clear();

        return [];
      }

      const shown =
        everShown.size > 0 && previous ? keepOrder(previous.value, fresh, idOf, everShown) : fresh;

      shown.forEach((item) => everShown.add(idOf(item)));

      return shown;
    },
  });

  return {
    load,
    items: items.asReadonly(),
    newCount: computed(() => countNewItems(items().map(idOf), (load.value() ?? []).map(idOf))),
    showNew: () => {
      const fresh = load.value() ?? [];

      fresh.forEach((item) => everShown.add(idOf(item)));
      items.set(fresh);
    },
  };
}

/**
 * What is shown keeps its place with its latest content, what is gone leaves, and what was shown
 * before and is back (after Undo) returns to its place in the answer.
 */
export function keepOrder<Item extends {}>(
  shown: Item[],
  fresh: Item[],
  idOf: (item: Item) => string,
  everShown: ReadonlySet<string>,
): Item[] {
  const freshById = new Map(fresh.map((item) => [idOf(item), item]));
  const kept = shown.flatMap((item) => freshById.get(idOf(item)) ?? []);
  const keptIds = new Set(kept.map(idOf));

  fresh.forEach((item, index) => {
    if (everShown.has(idOf(item)) && !keptIds.has(idOf(item))) {
      kept.splice(index, 0, item);
    }
  });

  return kept;
}
