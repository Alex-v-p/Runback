/**
 * A long list (rule 74): 60 at a time by itself while scrolling, a failed part keeps what was
 * loaded, what is new waits for Show them, and Back or a reload come back to the same height. The
 * rules for what is shown, held back and removed are in loaded-stretch.ts.
 */

import { DOCUMENT } from '@angular/common';
import { DestroyRef, Signal, computed, effect, inject, signal, untracked } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Navigation, NavigationStart, Router } from '@angular/router';
import { Observable, Subscription, defer, map, of, switchMap } from 'rxjs';

import { ApiError, isNoAnswerStatus } from '../../core/api/api-error';
import {
  GIVE_UP_AFTER_MS,
  Load,
  LoadPhase,
  SHAPES_AFTER_MS,
  SLOW_AFTER_MS,
  createLoad,
} from '../../core/api/load';
import { PageOpening } from '../../core/navigation/page-opening';
import { PageScroll } from '../../core/navigation/page-scroll';
import { ServerStatus } from '../../core/server/server-status';
import {
  ListPart,
  LoadedStretch,
  addNextPart,
  countHeldBack,
  lookAgain,
  removeItems,
  showHeldBack,
  takeFirstPart,
} from './loaded-stretch';
import { lookAtStretch } from './look-at-stretch';

export type { ListPart } from './loaded-stretch';

export const PART_SIZE = 60;

export interface LongListOptions<Item> {
  /**
   * `cursor` is null for the first part. A look asks for other numbers than a part, from 1 to 200.
   */
  fetch: (cursor: string | null, limit: number) => Observable<ListPart<Item>>;
  idOf: (item: Item) => string;
  /** Names this list, with its filters, for coming back to it. */
  key?: () => string;
}

export interface LongList<Item> {
  /** The first part and its phases; later its value is all that is loaded, new items included. */
  readonly first: Load<ListPart<Item>>;
  readonly items: Signal<Item[]>;
  /** For "4 new files." */
  readonly newCount: Signal<number>;
  readonly loadingMore: Signal<boolean>;
  /** How long the next part has been on its way (rule 381); `waiting` when none is. */
  readonly morePhase: Signal<LoadPhase>;
  readonly moreFailed: Signal<boolean>;
  readonly hasMore: Signal<boolean>;
  /**
   * How many there are, once the end is reached of a list that needed more than one part. Null while
   * new ones wait, as it would leave them out.
   */
  readonly allCount: Signal<number | null>;
  loadMore(): void;
  /** After a part failed, or instead of one that takes long. */
  tryAgain(): void;
  showNew(): void;
  /** What was on screen and isn't now, for taking off its tick. */
  readonly dropped: Signal<ReadonlySet<string>>;
  /** After an own action took items out of the list. The look after Undo puts them back. */
  remove(ids: Iterable<string>): void;
  /** For another subject, such as other filters. */
  restart(): void;
}

interface Height {
  count: number;
  scrollY: number;
}

/** An answer, and what it makes of the stretch as it is by then. */
interface Looked<Item> {
  part: ListPart<Item>;
  next: (now: LoadedStretch<Item> | undefined) => LoadedStretch<Item>;
}

const STORAGE_PREFIX = 'runback.list.';

/** After one of these the owner is busy, so the page no longer jumps to the kept height. */
const OWNER_EVENTS = ['keydown', 'pointerdown', 'wheel', 'touchstart'];

/** Call in an injection context. */
export function createLongList<Item>({ fetch, idOf, key }: LongListOptions<Item>): LongList<Item> {
  const view = inject(DOCUMENT).defaultView;
  const router = inject(Router);
  const serverStatus = inject(ServerStatus);
  const pageOpening = inject(PageOpening);
  const pageScroll = inject(PageScroll);

  /** Undefined until the first answer. */
  const stretch = signal<LoadedStretch<Item> | undefined>(undefined);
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
  let ownerIsBusy = false;

  // Not earlier: it asks at once, and an answer may come at once too.
  const load = createLoad(look);
  const first: Load<ListPart<Item>> = { ...load, restart };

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

  /** While the page is still there: once it is taken away, the height is no longer its own. */
  function keepHeight(): void {
    const count = stretch()?.shown.length;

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

      const height: Height = { count, scrollY: pageOpening.scrollY() };

      view.sessionStorage.setItem(STORAGE_PREFIX + key(), JSON.stringify(height));
    } catch {
      // Without storage the list starts at the top again.
    }
  }

  function giveWay(): void {
    ownerIsBusy = true;
    comingBackTo = null;
    clearTimeout(scrollTimer);
  }

  /** Loads parts until as many are there as before, then scrolls to where it was. */
  function comeBack(): void {
    if (!comingBackTo) {
      return;
    }

    const { shown = [], cursor = null } = stretch() ?? {};

    if (shown.length < comingBackTo.count && cursor !== null) {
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

  /** The first part, or a look at everything that is loaded. */
  function look(): Observable<ListPart<Item>> {
    return defer(() => {
      const before = untracked(stretch);
      const wasEmpty = !before?.shown.length;
      const answer = wasEmpty ? askFirstPart(before) : askWholeStretch(before);

      return answer.pipe(
        switchMap(({ part, next }) => {
          const now = untracked(stretch);
          const isEmpty = !now?.shown.length;

          // A part arrived or the last item left in the meantime: the answer is about another stretch.
          if (now?.cursor !== before?.cursor || isEmpty !== wasEmpty) {
            return look();
          }

          take(next(now), wasEmpty);

          return of(part);
        }),
      );
    });
  }

  function askFirstPart(before: LoadedStretch<Item> | undefined): Observable<Looked<Item>> {
    return fetch(null, PART_SIZE).pipe(
      map((part) => ({ part, next: () => takeFirstPart(part, idOf, before?.places) })),
    );
  }

  function askWholeStretch(before: LoadedStretch<Item>): Observable<Looked<Item>> {
    return lookAtStretch({
      fetch,
      idOf,
      cursor: before.cursor,
      shownCount: before.shown.length,
      knownCount: before.known.length,
    }).pipe(
      map((answer) => ({
        part: { items: answer.items, next_cursor: answer.cursor, total: answer.total },
        next: (now = before) => lookAgain(now, answer, idOf),
      })),
    );
  }

  function take(next: LoadedStretch<Item>, startsOver: boolean): void {
    // A part on its way, or its failure, belongs to a cursor that is no longer there.
    if (startsOver || next.cursor === null) {
      stopPart();
      morePhase.set('waiting');
    }

    stretch.set(next);
  }

  function restart(): void {
    untracked(() => {
      stopPart();
      morePhase.set('waiting');
      clearTimeout(scrollTimer);
      comingBackTo = ownerIsBusy ? null : readHeight();

      stretch.set(undefined);
      load.restart();
    });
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
    // The owner may read on before trying again.
    comingBackTo = null;
    morePhase.set('failed');
    moreFailed.set(true);

    if (error instanceof ApiError && isNoAnswerStatus(error.status)) {
      serverStatus.check();
    }
  }

  function loadMore(): void {
    const next = stretch()?.cursor;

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
        stopPart();
        morePhase.set('waiting');
        stretch.update((now) => now && addNextPart(now, part, idOf));
        comeBack();
      },
      error: partFailed,
    });

    // An answer that came at once has finished already, and may have asked for the next part.
    if (!subscription.closed) {
      pending = subscription;
    }
  }

  const shown = computed(() => stretch()?.shown ?? []);

  const newCount = computed(() => {
    const now = stretch();

    return now ? countHeldBack(now, idOf) : 0;
  });

  const dropped = computed<ReadonlySet<string>>(() => {
    const now = stretch();
    const shownIds = new Set(now?.shown.map(idOf));

    return new Set((now?.places ?? []).filter((id) => !shownIds.has(id)));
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
      ownerIsBusy = false;
    }
  });

  view?.addEventListener('pagehide', keepHeight);
  OWNER_EVENTS.forEach((name) =>
    view?.addEventListener(name, giveWay, { capture: true, passive: true }),
  );

  inject(DestroyRef).onDestroy(() => {
    stopOwning();
    pending?.unsubscribe();
    timers.forEach(clearTimeout);
    clearTimeout(scrollTimer);
    view?.removeEventListener('pagehide', keepHeight);
    OWNER_EVENTS.forEach((name) => view?.removeEventListener(name, giveWay, { capture: true }));
  });

  return {
    first,
    items: shown,
    newCount,
    dropped,
    loadingMore: loadingMore.asReadonly(),
    morePhase: morePhase.asReadonly(),
    moreFailed: moreFailed.asReadonly(),
    hasMore: computed(() => !!stretch()?.cursor),
    allCount: computed(() => {
      const count = shown().length;
      const isAll = stretch()?.cursor === null && newCount() === 0;

      return isAll && count > PART_SIZE ? count : null;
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
        const now = stretch();

        if (now) {
          take(showHeldBack(now, idOf), now.top !== null);
        }
      }),
    remove: (ids) =>
      untracked(() => stretch.update((now) => now && removeItems(now, new Set(ids), idOf))),
    restart,
  };
}
