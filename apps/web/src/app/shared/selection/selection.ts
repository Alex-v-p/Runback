/** Ticking several items of a list (board S04, rules 58, 59 and 193). */

import { DestroyRef, Signal, computed, inject, signal } from '@angular/core';
import { Observable } from 'rxjs';

import { Shortcuts } from '../../core/keyboard/shortcuts';
import { formatCount } from '../../core/format/numbers';
import { BackCloses, BackHandle } from '../../core/navigation/back-closes';
import { Selecting } from '../../core/navigation/selecting';
import type { MediaKind } from '../library/still';

/** One action takes at most this many. */
export const MOST_AT_ONCE = 500;

/** What the bar needs to know of a ticked item. */
export interface SelectableItem {
  id: string;
  kind: MediaKind;
  bookmarked?: boolean;
  hidden?: boolean;
  /** Its place can't be reached now. */
  away?: boolean;
  gameId?: string | null;
}

export interface SelectionOptions<Item> {
  /** What is loaded, in the order shown. */
  items: Signal<Item[]>;
  /** How many the whole list holds, also what isn't loaded. */
  total?: Signal<number>;
  /**
   * The first items of the whole list, for Select all. ASSUMPTION(shared-05): the API has no such
   * call; a page that can't give it ticks what is loaded.
   */
  fetchFirst?: (count: number) => Observable<Item[]>;
}

export interface Selection<Item extends SelectableItem> {
  readonly active: Signal<boolean>;
  readonly ticked: Signal<Item[]>;
  /** A tick was refused, or Select all stopped at the most at once. */
  readonly tooMany: Signal<boolean>;
  /** The box above the list. */
  readonly all: Signal<boolean | 'mixed'>;
  /** "Select all 8" or "Select the first 500". */
  readonly allLabel: Signal<string>;
  /** "All 8" or "First 500", in the bar of the phone. */
  readonly shortAllLabel: Signal<string>;
  isTicked(id: string): boolean;
  /** By Select in a menu or the tools, or by Space or holding an item. */
  start(item?: Item): void;
  toggle(item: Item): void;
  /** Shift click, or Shift and an arrow: everything from the last tick up to this one. */
  extendTo(item: Item): void;
  selectAll(): void;
  /** The box above the list: all, and pressed again none. */
  toggleAll(): void;
  /** After other filters or a search: what left the list drops out. */
  retain(ids: ReadonlySet<string>): void;
  /** Done, Esc, the phone's back button, and an action that worked. */
  done(): void;
}

/** Call in an injection context; leaving the page ends the selecting. */
export function createSelection<Item extends SelectableItem>({
  items,
  total,
  fetchFirst,
}: SelectionOptions<Item>): Selection<Item> {
  const shortcuts = inject(Shortcuts);
  const backCloses = inject(BackCloses);
  const selecting = inject(Selecting);

  const active = signal(false);
  const ticked = signal<Item[]>([]);
  const tooMany = signal(false);

  let stops: (() => void)[] = [];
  let backHandle: BackHandle | null = null;
  let anchor: string | null = null;

  const ids = computed(() => new Set(ticked().map((item) => item.id)));
  const listSize = computed(() => Math.max(total?.() ?? 0, items().length));
  const above = computed(() => listSize() > MOST_AT_ONCE);

  /** Ticks as many as still fit, in the order given. */
  function add(more: Item[]): void {
    const fresh = more.filter((item) => !ids().has(item.id));
    const room = MOST_AT_ONCE - ticked().length;

    if (fresh.length > room) {
      tooMany.set(true);
    }

    ticked.set([...ticked(), ...fresh.slice(0, room)]);
  }

  function remove(id: string): void {
    ticked.set(ticked().filter((item) => item.id !== id));
    tooMany.set(false);
  }

  function selectAll(): void {
    if (above()) {
      tooMany.set(true);
    }

    const wanted = Math.min(listSize(), MOST_AT_ONCE);

    if (fetchFirst && items().length < wanted) {
      fetchFirst(wanted).subscribe((first) => active() && add(first));
    } else {
      add(items());
    }
  }

  function start(item?: Item): void {
    if (!active()) {
      active.set(true);
      stops = [shortcuts.on('Escape', done), shortcuts.on('ctrl+a', selectAll), selecting.start()];
      backHandle = backCloses.register(() => {
        done();

        return true;
      });
    }

    if (item) {
      add([item]);
      anchor = item.id;
    }
  }

  function done(): void {
    active.set(false);
    ticked.set([]);
    tooMany.set(false);
    anchor = null;
    stops.forEach((stop) => stop());
    stops = [];
    void backHandle?.release();
    backHandle = null;
  }

  inject(DestroyRef).onDestroy(done);

  const all = computed(() => {
    if (ticked().length === 0) {
      return false;
    }

    return ticked().length >= Math.min(listSize(), MOST_AT_ONCE) ? true : 'mixed';
  });

  return {
    active: active.asReadonly(),
    ticked: ticked.asReadonly(),
    tooMany: tooMany.asReadonly(),
    all,
    allLabel: computed(() =>
      above() ? `Select the first ${MOST_AT_ONCE}` : `Select all ${formatCount(listSize())}`,
    ),
    shortAllLabel: computed(() =>
      above() ? `First ${MOST_AT_ONCE}` : `All ${formatCount(listSize())}`,
    ),
    isTicked: (id) => ids().has(id),
    start,
    toggle: (item) => {
      start();

      if (ids().has(item.id)) {
        remove(item.id);
      } else {
        add([item]);
      }

      anchor = item.id;
    },
    extendTo: (item) => {
      start();

      const list = items();
      const from = list.findIndex((each) => each.id === anchor);
      const to = list.findIndex((each) => each.id === item.id);

      if (from < 0 || to < 0) {
        add([item]);
      } else {
        add(list.slice(Math.min(from, to), Math.max(from, to) + 1));
      }
    },
    selectAll: () => {
      start();
      selectAll();
    },
    toggleAll: () => {
      start();

      if (all() === true) {
        ticked.set([]);
        tooMany.set(false);
      } else {
        selectAll();
      }
    },
    retain: (stillThere) => {
      ticked.set(ticked().filter((item) => stillThere.has(item.id)));
    },
    done,
  };
}
