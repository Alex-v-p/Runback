/**
 * A long list (rule 74): 60 at a time by itself while scrolling, a failed part keeps what was
 * loaded, what is new waits for Show them, and Back or a reload come back to the same height.
 */

import { DOCUMENT } from '@angular/common';
import { DestroyRef, Signal, computed, inject, linkedSignal, signal } from '@angular/core';
import { Observable, Subscription } from 'rxjs';

import { Load, createLoad } from '../../core/api/load';
import { countNewItems } from '../../core/refresh/new-items';

export const PART_SIZE = 60;

/** How the list endpoints of the API answer. */
export interface ListPart<Item> {
  items: Item[];
  next_cursor?: string | null;
  total?: number;
}

export interface LongListOptions<Item> {
  /** `cursor` is null for the first part. */
  fetch: (cursor: string | null, limit: number) => Observable<ListPart<Item>>;
  idOf: (item: Item) => string;
  /** Names this list, with its filters, for coming back to it. */
  key?: () => string;
}

export interface LongList<Item> {
  /** The first part and its phases. */
  readonly first: Load<ListPart<Item>>;
  readonly items: Signal<Item[]>;
  /** For "4 new files." */
  readonly newCount: Signal<number>;
  readonly loadingMore: Signal<boolean>;
  readonly moreFailed: Signal<boolean>;
  readonly hasMore: Signal<boolean>;
  /** The end is reached of a list that needed more than one part. */
  readonly allCount: Signal<number | null>;
  loadMore(): void;
  /** After a part failed. */
  tryAgain(): void;
  showNew(): void;
  /** For another subject, such as other filters. */
  restart(): void;
}

interface Height {
  count: number;
  scrollY: number;
}

const STORAGE_PREFIX = 'runback.list.';

/** Call in an injection context. */
export function createLongList<Item>({ fetch, idOf, key }: LongListOptions<Item>): LongList<Item> {
  const view = inject(DOCUMENT).defaultView;
  const first = createLoad(() => fetch(null, PART_SIZE));

  // Taken from the first answer only: a later look never moves what is on screen.
  const items = linkedSignal<ListPart<Item> | undefined, Item[] | undefined>({
    source: first.value,
    computation: (fresh, previous) => (fresh ? (previous?.value ?? fresh.items) : undefined),
  });
  const cursor = linkedSignal<ListPart<Item> | undefined, string | null | undefined>({
    source: first.value,
    computation: (fresh, previous) => {
      if (!fresh) {
        return undefined;
      }

      return previous?.value === undefined ? (fresh.next_cursor ?? null) : previous.value;
    },
  });
  const loadingMore = signal(false);
  const moreFailed = signal(false);

  let pending: Subscription | undefined;
  let comingBackTo = readHeight();

  function readHeight(): Height | null {
    try {
      const text = key && view?.sessionStorage.getItem(STORAGE_PREFIX + key());

      return text ? (JSON.parse(text) as Height) : null;
    } catch {
      return null;
    }
  }

  function keepHeight(): void {
    const count = items()?.length;

    if (!key || !view || !count) {
      return;
    }

    try {
      const height: Height = { count, scrollY: view.scrollY };

      view.sessionStorage.setItem(STORAGE_PREFIX + key(), JSON.stringify(height));
    } catch {
      // Without storage the list starts at the top again.
    }
  }

  /** Loads parts until as many are there as before, then scrolls to where it was. */
  function comeBack(): void {
    if (!comingBackTo) {
      return;
    }

    if ((items()?.length ?? 0) < comingBackTo.count && cursor()) {
      loadMore();

      return;
    }

    const { scrollY } = comingBackTo;

    comingBackTo = null;
    // After the list is drawn.
    setTimeout(() => view?.scrollTo(0, scrollY));
  }

  function loadMore(): void {
    const next = cursor();

    if (loadingMore() || moreFailed() || !next) {
      return;
    }

    loadingMore.set(true);

    pending = fetch(next, PART_SIZE).subscribe({
      next: (part) => {
        const shown = items() ?? [];
        const shownIds = new Set(shown.map(idOf));

        items.set([...shown, ...part.items.filter((item) => !shownIds.has(idOf(item)))]);
        cursor.set(part.next_cursor ?? null);
        loadingMore.set(false);
        comeBack();
      },
      error: () => {
        loadingMore.set(false);
        moreFailed.set(true);
      },
    });
  }

  const shownItems = computed(() => {
    const shown = items() ?? [];
    const fresh = new Map((first.value()?.items ?? []).map((item) => [idOf(item), item]));

    // What a later look knows better, such as a state, in place.
    return shown.map((item) => fresh.get(idOf(item)) ?? item);
  });

  const stopPending = () => {
    pending?.unsubscribe();
    loadingMore.set(false);
    moreFailed.set(false);
  };

  view?.addEventListener('pagehide', keepHeight);

  inject(DestroyRef).onDestroy(() => {
    keepHeight();
    pending?.unsubscribe();
    view?.removeEventListener('pagehide', keepHeight);
  });

  return {
    first,
    items: shownItems,
    newCount: computed(() => {
      const fresh = first.value()?.items ?? [];

      return countNewItems(shownItems().map(idOf), fresh.map(idOf));
    }),
    loadingMore: loadingMore.asReadonly(),
    moreFailed: moreFailed.asReadonly(),
    hasMore: computed(() => !!cursor()),
    allCount: computed(() => {
      const count = items()?.length ?? 0;

      return cursor() === null && count > PART_SIZE ? count : null;
    }),
    loadMore,
    tryAgain: () => {
      moreFailed.set(false);
      loadMore();
    },
    showNew: () => {
      const fresh = first.value();

      if (fresh) {
        stopPending();
        items.set(fresh.items);
        cursor.set(fresh.next_cursor ?? null);
      }
    },
    restart: () => {
      stopPending();
      comingBackTo = null;
      first.restart();
    },
  };
}
