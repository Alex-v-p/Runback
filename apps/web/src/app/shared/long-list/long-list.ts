/**
 * A long list (rule 74): 60 at a time by itself while scrolling, a failed part keeps what was
 * loaded, what is new waits for Show them, and Back or a reload come back to the same height.
 */

import { DOCUMENT } from '@angular/common';
import {
  DestroyRef,
  Signal,
  computed,
  effect,
  inject,
  linkedSignal,
  signal,
  untracked,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Navigation, NavigationStart, Router } from '@angular/router';
import { Observable, Subscription } from 'rxjs';

import { ApiError, isNoAnswerStatus } from '../../core/api/api-error';
import {
  GIVE_UP_AFTER_MS,
  Load,
  LoadPhase,
  SHAPES_AFTER_MS,
  SLOW_AFTER_MS,
  createLoad,
} from '../../core/api/load';
import { PageScroll } from '../../core/navigation/page-scroll';
import { keepOrder } from '../../core/refresh/held-list';
import { ServerStatus } from '../../core/server/server-status';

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
  /** How long the next part has been on its way (rule 381); `waiting` when none is. */
  readonly morePhase: Signal<LoadPhase>;
  readonly moreFailed: Signal<boolean>;
  readonly hasMore: Signal<boolean>;
  /** The end is reached of a list that needed more than one part. */
  readonly allCount: Signal<number | null>;
  loadMore(): void;
  /** After a part failed, or instead of one that takes long. */
  tryAgain(): void;
  showNew(): void;
  /** After an own action took items out of the list, also out of later parts. */
  remove(ids: Iterable<string>): void;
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
  const router = inject(Router);
  const serverStatus = inject(ServerStatus);
  const pageScroll = inject(PageScroll);
  const first = createLoad(() => fetch(null, PART_SIZE));

  // What has been on screen, so that it is never counted as new and Undo puts it back.
  const everShown = new Set<string>();

  // A later look never moves what is on screen: it only updates it and takes out what is gone.
  const items = linkedSignal<ListPart<Item> | undefined, Item[] | undefined>({
    source: first.value,
    computation: (fresh, previous) => {
      if (!fresh) {
        return undefined;
      }

      // Read before anything else, so the first answer's cursor is taken and not a later one's.
      const moreToLoad = !!cursor();
      const shown = previous?.value;
      const next = shown ? lookedAgain(shown, fresh, moreToLoad) : fresh.items;

      next.forEach((item) => everShown.add(idOf(item)));

      return next;
    },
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
  const morePhase = signal<LoadPhase>('waiting');
  const moreFailed = signal(false);

  let pending: Subscription | undefined;
  let timers: ReturnType<typeof setTimeout>[] = [];
  let scrollTimer: ReturnType<typeof setTimeout> | undefined;

  // The height is put back after Back and a reload only, not on a new visit.
  let returning = untracked(() =>
    isReturning(router.currentNavigation() ?? router.lastSuccessfulNavigation()),
  );
  let comingBackTo = readHeight();

  // With a height of its own to come back to, the list is the only one that scrolls there.
  const stopOwning = pageScroll.leaveTo(() => returning && untracked(readHeight) !== null);

  function isReturning(navigation: Navigation | null): boolean {
    if (!navigation) {
      return false;
    }

    // The line on top leads back with a navigation of its own.
    if (navigation.trigger === 'popstate' || navigation.extras.state?.['returning']) {
      return true;
    }

    const [load] = view?.performance?.getEntriesByType?.('navigation') ?? [];
    const loadType = (load as PerformanceNavigationTiming | undefined)?.type;

    return navigation.id === 1 && (loadType === 'reload' || loadType === 'back_forward');
  }

  function readHeight(): Height | null {
    try {
      const text = returning && key && view?.sessionStorage.getItem(STORAGE_PREFIX + key());

      return text ? (JSON.parse(text) as Height) : null;
    } catch {
      return null;
    }
  }

  /** While the page is still on screen: once it is taken away, `scrollY` is no longer its own. */
  function keepHeight(): void {
    const count = items()?.length;

    // Still on the way back: what was kept before is the better answer.
    if (!key || !view || comingBackTo) {
      return;
    }

    try {
      // Left before anything was there: an older height would be wrong for this visit.
      if (!count) {
        view.sessionStorage.removeItem(STORAGE_PREFIX + key());

        return;
      }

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

    clearTimeout(scrollTimer);
    // After the list is drawn. Until then, leaving keeps the height that was kept before.
    scrollTimer = setTimeout(() => {
      comingBackTo = null;
      view?.scrollTo(0, scrollY);
    });
  }

  /** What is shown after a later look at the first part. */
  function lookedAgain(shown: Item[], fresh: ListPart<Item>, moreToLoad: boolean): Item[] {
    const shownIds = shown.map(idOf);
    const freshIds = fresh.items.map(idOf);
    const gone = goneIds(shownIds, freshIds, !fresh.next_cursor, moreToLoad);
    const inFresh = new Set(freshIds);

    // Those of later parts, which the first part says nothing about.
    const beyond = shown.filter((item) => !inFresh.has(idOf(item)) && !gone.has(idOf(item)));

    return keepOrder<Item & {}>(
      shown as (Item & {})[],
      [...fresh.items, ...beyond] as (Item & {})[],
      idOf,
      everShown,
    );
  }

  function stopPart(): void {
    pending?.unsubscribe();
    pending = undefined;
    timers.forEach(clearTimeout);
    timers = [];
    loadingMore.set(false);
    moreFailed.set(false);
  }

  function partFailed(error: unknown): void {
    stopPart();
    morePhase.set('failed');
    moreFailed.set(true);

    if (error instanceof ApiError && isNoAnswerStatus(error.status)) {
      serverStatus.check();
    }
  }

  function loadMore(): void {
    const next = cursor();

    if (loadingMore() || moreFailed() || !next) {
      return;
    }

    // After Try again the shapes stay.
    const retried = morePhase() === 'slow' || morePhase() === 'failed';

    loadingMore.set(true);
    morePhase.set(retried ? 'shapes' : 'waiting');

    timers = [
      setTimeout(() => morePhase.set('shapes'), SHAPES_AFTER_MS),
      setTimeout(() => morePhase.set('slow'), SLOW_AFTER_MS),
      setTimeout(() => partFailed(new ApiError(0, 'too_slow', 'Too slow', '')), GIVE_UP_AFTER_MS),
    ];

    const subscription = fetch(next, PART_SIZE).subscribe({
      next: (part) => {
        const shown = items() ?? [];
        const shownIds = new Set(shown.map(idOf));
        const added = part.items.filter((item) => !shownIds.has(idOf(item)));

        stopPart();
        morePhase.set('waiting');
        added.forEach((item) => everShown.add(idOf(item)));
        items.set([...shown, ...added]);
        cursor.set(part.next_cursor ?? null);
        comeBack();
      },
      error: partFailed,
    });

    // An answer that came at once has finished already, and may have asked for the next part.
    if (!subscription.closed) {
      pending = subscription;
    }
  }

  const newCount = computed(() => {
    const freshIds = (first.value()?.items ?? []).map(idOf);
    const shownIds = new Set((items() ?? []).map(idOf));

    // While there is more to load, what follows the last shown item is the next part, not new.
    const lastShared = cursor() ? lastIndexIn(freshIds, shownIds) : -1;
    const inPlace = lastShared < 0 ? freshIds : freshIds.slice(0, lastShared);

    return inPlace.filter((id) => !shownIds.has(id) && !everShown.has(id)).length;
  });

  // Coming back, also when the first part is all there was.
  effect(() => {
    if (first.value()) {
      untracked(comeBack);
    }
  });

  router.events.pipe(takeUntilDestroyed()).subscribe((event) => {
    if (event instanceof NavigationStart) {
      keepHeight();
      clearTimeout(scrollTimer);
      returning = untracked(() => isReturning(router.currentNavigation()));
    }
  });

  view?.addEventListener('pagehide', keepHeight);

  inject(DestroyRef).onDestroy(() => {
    stopOwning();
    pending?.unsubscribe();
    timers.forEach(clearTimeout);
    clearTimeout(scrollTimer);
    view?.removeEventListener('pagehide', keepHeight);
  });

  return {
    first,
    items: computed(() => items() ?? []),
    newCount,
    loadingMore: loadingMore.asReadonly(),
    morePhase: morePhase.asReadonly(),
    moreFailed: moreFailed.asReadonly(),
    hasMore: computed(() => !!cursor()),
    allCount: computed(() => {
      const count = items()?.length ?? 0;

      return cursor() === null && count > PART_SIZE ? count : null;
    }),
    // Untracked: an effect that calls these must not depend on what they read.
    loadMore: () => untracked(loadMore),
    tryAgain: () =>
      untracked(() => {
        stopPart();
        loadMore();
      }),
    showNew: () =>
      untracked(() => {
        const fresh = first.value();

        if (fresh) {
          stopPart();
          morePhase.set('waiting');
          fresh.items.forEach((item) => everShown.add(idOf(item)));
          items.set(fresh.items);
          cursor.set(fresh.next_cursor ?? null);
        }
      }),
    remove: (ids) =>
      untracked(() => {
        const removed = new Set(ids);

        items.set(items()?.filter((item) => !removed.has(idOf(item))));
      }),
    restart: () =>
      untracked(() => {
        stopPart();
        morePhase.set('waiting');
        clearTimeout(scrollTimer);
        comingBackTo = readHeight();

        // Set here: nobody may read the list between now and the next answer.
        everShown.clear();
        items.set(undefined);
        cursor.set(undefined);
        first.restart();
      }),
  };
}

/**
 * Which shown items a new first part proves to be gone. An item that only new ones pushed past its
 * end stays.
 */
function goneIds(
  shownIds: string[],
  freshIds: string[],
  wholeList: boolean,
  moreToLoad: boolean,
): Set<string> {
  const fresh = new Set(freshIds);
  const missing = (ids: string[]) => ids.filter((id) => !fresh.has(id));

  if (wholeList) {
    return new Set(missing(shownIds));
  }

  const lastShared = lastIndexIn(shownIds, fresh);

  if (lastShared < 0) {
    return new Set();
  }

  // What the first part holds after the last item on screen moved up from the next part, into the
  // room of as many items that are gone.
  const movedUp = freshIds.length - 1 - lastIndexIn(freshIds, new Set(shownIds));
  const after = shownIds.slice(lastShared + 1);
  const goneAfter = moreToLoad && after.length <= movedUp ? after : [];

  return new Set([...missing(shownIds.slice(0, lastShared)), ...goneAfter]);
}

function lastIndexIn(ids: string[], others: ReadonlySet<string>): number {
  for (let index = ids.length - 1; index >= 0; index--) {
    if (others.has(ids[index])) {
      return index;
    }
  }

  return -1;
}
