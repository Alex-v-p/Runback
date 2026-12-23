/** A list that is looked up again never moves by itself (rule 382). */

import { Signal, computed, linkedSignal, signal, untracked } from '@angular/core';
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
  const base = createLoad(request);
  const everShown = new Set<string>();

  // Counted here because nobody may read the list between `restart()` and the next answer.
  const subject = signal(0);
  const load: Load<Item[]> = {
    ...base,
    restart: () =>
      untracked(() => {
        subject.update((number) => number + 1);
        base.restart();
      }),
  };

  const items = linkedSignal<{ subject: number; fresh: Item[] | undefined }, Item[]>({
    source: () => ({ subject: subject(), fresh: load.value() }),
    computation: ({ subject: current, fresh }, previous) => {
      if (!fresh || previous?.source.subject !== current) {
        everShown.clear();
      }

      if (!fresh) {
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
 * before and is back (after Undo) returns behind the item it follows in the answer.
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
    if (!everShown.has(idOf(item)) || keptIds.has(idOf(item))) {
      return;
    }

    // Not by its number in the answer: that also counts the new items, which are held back.
    const before = fresh
      .slice(0, index)
      .filter((each) => keptIds.has(idOf(each)))
      .at(-1);
    const at = before ? kept.findIndex((each) => idOf(each) === idOf(before)) + 1 : 0;

    kept.splice(at, 0, item);
    keptIds.add(idOf(item));
  });

  return kept;
}
