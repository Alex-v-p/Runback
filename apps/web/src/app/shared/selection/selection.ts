/** Ticking several items of a list (board S04, rules 58, 59 and 193). */

import { DOCUMENT } from '@angular/common';
import {
  DestroyRef,
  Injector,
  Signal,
  afterNextRender,
  computed,
  effect,
  inject,
  signal,
  untracked,
} from '@angular/core';
import { Observable, Subscription } from 'rxjs';

import { ERROR_TEXT } from '../../core/format/errors';
import { formatCount } from '../../core/format/numbers';
import { returnFocus } from '../../core/keyboard/focus';
import { Shortcuts } from '../../core/keyboard/shortcuts';
import { Messages } from '../../core/messages/messages';
import { BackCloses, BackHandle } from '../../core/navigation/back-closes';
import { Selecting } from '../../core/navigation/selecting';
import type { MediaKind } from '../library/still';

/** One action takes at most this many. */
export const MOST_AT_ONCE = 500;

// Focus in these is not on an item of the list.
const NOT_ITEMS = 'app-selection-bar, app-select-all, app-message-outlet, dialog, [role="menu"]';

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
   * call; a page that can't give it ticks what is loaded, and Select all names that number.
   */
  fetchFirst?: (count: number) => Observable<Item[]>;
  /** What the list took off the screen, as `LongList.dropped`: it loses its tick. */
  dropped?: Signal<ReadonlySet<string>>;
}

export interface Selection<Item extends SelectableItem> {
  readonly active: Signal<boolean>;
  readonly ticked: Signal<Item[]>;
  /** A tick was refused, or Select all stopped at the most at once. */
  readonly tooMany: Signal<boolean>;
  /** An action is being saved: the ticks stay as they are and selecting can't be ended. */
  readonly working: Signal<boolean>;
  /** Select all waits for items that aren't loaded. */
  readonly selectingAll: Signal<boolean>;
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
  /** Around an action that is saved; end it before `done`. */
  setWorking(on: boolean): void;
  /**
   * Done, Esc, the phone's back button, and an action that worked. Close the dialog of that action
   * in the same go, as it keeps the focus while it is open.
   */
  done(): void;
}

/** Call in an injection context; leaving the page ends the selecting. */
export function createSelection<Item extends SelectableItem>({
  items,
  total,
  fetchFirst,
  dropped,
}: SelectionOptions<Item>): Selection<Item> {
  const shortcuts = inject(Shortcuts);
  const backCloses = inject(BackCloses);
  const selecting = inject(Selecting);
  const messages = inject(Messages);
  const document = inject(DOCUMENT);
  const injector = inject(Injector);

  const active = signal(false);
  const tooMany = signal(false);
  const working = signal(false);
  const selectingAll = signal(false);

  // The items as they were when ticked; what is loaded may know them better by now.
  const chosen = signal<Item[]>([]);
  const ticked = computed(() => {
    const latest = new Map(items().map((item) => [item.id, item]));

    return chosen().map((item) => latest.get(item.id) ?? item);
  });

  let stops: (() => void)[] = [];
  let backHandle: BackHandle | null = null;
  let anchor: string | null = null;
  let fetching: Subscription | undefined;
  let lastItem: HTMLElement | null = null;

  const ids = computed(() => new Set(chosen().map((item) => item.id)));
  // Without a way to fetch the rest, "all" is what is loaded.
  const listSize = computed(() =>
    fetchFirst ? Math.max(total?.() ?? 0, items().length) : items().length,
  );
  const above = computed(() => listSize() > MOST_AT_ONCE);

  /** Ticks as many as still fit, in the order given. */
  function add(more: Item[]): void {
    const fresh = more.filter((item) => !ids().has(item.id));
    const room = MOST_AT_ONCE - chosen().length;

    if (fresh.length > room) {
      tooMany.set(true);
    }

    chosen.set([...chosen(), ...fresh.slice(0, room)]);
  }

  function stopFetching(): void {
    fetching?.unsubscribe();
    fetching = undefined;
    selectingAll.set(false);
  }

  function clearTicks(): void {
    stopFetching();
    chosen.set([]);
    tooMany.set(false);
  }

  function remove(id: string): void {
    chosen.set(chosen().filter((item) => item.id !== id));
    tooMany.set(false);

    if (chosen().length === 0) {
      stopFetching();
    }
  }

  function selectAll(): void {
    if (working()) {
      return;
    }

    stopFetching();

    if (above()) {
      tooMany.set(true);
    }

    const wanted = Math.min(listSize(), MOST_AT_ONCE);

    if (!fetchFirst || items().length >= wanted) {
      add(items());

      return;
    }

    selectingAll.set(true);

    const subscription = fetchFirst(wanted).subscribe({
      next: (first) => {
        selectingAll.set(false);
        add(first);
      },
      error: () => {
        selectingAll.set(false);
        messages.failed(ERROR_TEXT.partFailed('The rest of the list'), {
          retry: () => active() && selectAll(),
          subject: 'select all',
        });
      },
    });

    fetching = subscription;
  }

  /** Remembers the item that had the focus last, for when selecting ends. */
  function noteFocus(target: EventTarget | null): void {
    if (target instanceof HTMLElement && target !== document.body && !target.closest(NOT_ITEMS)) {
      lastItem = target;
    }
  }

  function start(item?: Item): void {
    if (!active()) {
      active.set(true);

      const note = (event: Event) => noteFocus(event.target);

      lastItem = null;
      noteFocus(document.activeElement);
      document.addEventListener('focusin', note);

      stops = [
        shortcuts.on('Escape', done),
        shortcuts.on('ctrl+a', selectAll),
        selecting.start(),
        () => document.removeEventListener('focusin', note),
      ];
      backHandle = backCloses.register(() => {
        done();

        // While an action is saved the list stays as it is.
        return !active();
      });
    }

    if (item && !working()) {
      add([item]);
      anchor = item.id;
    }
  }

  function end(): void {
    active.set(false);
    working.set(false);
    clearTicks();
    anchor = null;
    stops.forEach((stop) => stop());
    stops = [];
    backHandle?.release();
    backHandle = null;
  }

  function done(): void {
    if (working() || !active()) {
      return;
    }

    end();

    giveFocusBack(lastItem);
  }

  /** Once the page is drawn: by then the item may have left the list, and a dialog has closed. */
  function giveFocusBack(item: HTMLElement | null): void {
    afterNextRender(
      () => {
        // A dialog that closed in this drawing gives the focus back first, to a hidden button.
        queueMicrotask(() => returnFocus(item, document));
      },
      { injector },
    );
  }

  function keepOnly(stays: (item: Item) => boolean): void {
    const kept = chosen().filter(stays);

    if (kept.length < chosen().length) {
      chosen.set(kept);
      tooMany.set(false);
    }
  }

  effect(() => {
    const gone = dropped?.();

    // While an action is saved the ticks stay as they are.
    if (gone && !working()) {
      untracked(() => keepOnly((item) => !gone.has(item.id)));
    }
  });

  // Leaving the page always ends it.
  inject(DestroyRef).onDestroy(end);

  const all = computed(() => {
    if (ticked().length === 0) {
      return false;
    }

    const everything = fetchFirst
      ? ticked().length >= Math.min(listSize(), MOST_AT_ONCE)
      : ticked().length >= MOST_AT_ONCE || items().every((item) => ids().has(item.id));

    return everything ? true : 'mixed';
  });

  return {
    active: active.asReadonly(),
    ticked,
    tooMany: tooMany.asReadonly(),
    working: working.asReadonly(),
    selectingAll: selectingAll.asReadonly(),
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
      if (working()) {
        return;
      }

      start();

      if (ids().has(item.id)) {
        remove(item.id);
      } else {
        add([item]);
      }

      anchor = item.id;
    },
    extendTo: (item) => {
      if (working()) {
        return;
      }

      start();

      const list = items();
      const from = list.findIndex((each) => each.id === anchor);
      const to = list.findIndex((each) => each.id === item.id);

      if (from < 0 || to < 0) {
        add([item]);
        anchor = item.id;
      } else {
        add(list.slice(Math.min(from, to), Math.max(from, to) + 1));
      }
    },
    selectAll: () => {
      start();
      selectAll();
    },
    toggleAll: () => {
      if (working()) {
        return;
      }

      start();

      if (all() === true) {
        clearTicks();
      } else {
        selectAll();
      }
    },
    retain: (stillThere) =>
      untracked(() => {
        stopFetching();
        keepOnly((item) => stillThere.has(item.id));
      }),
    setWorking: (on) =>
      untracked(() => {
        if (on) {
          stopFetching();
        }

        working.set(on);
      }),
    done,
  };
}
