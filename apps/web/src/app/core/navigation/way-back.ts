import { DOCUMENT, Location } from '@angular/common';
import { DestroyRef, Injectable, computed, inject, signal, untracked } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRouteSnapshot, NavigationEnd, NavigationStart, Router } from '@angular/router';

import { BARE_PAGE, PageData, isSamePage, pageData } from './page-data';
import { PageHead } from './page-head';
import { PageOpening } from './page-opening';
import { WindowSize } from './window-size';

/** Where the owner was on a page: the link that was used and how far it had scrolled. */
export interface Spot {
  item: string | null;
  /** The `data-roving-item` of the card or row, where it has one: two can have the same link. */
  key?: string;
  scrollY: number;
}

/** The line on top that leads back to where the owner started (rules 78 to 81). */
export interface WayBackLine extends Spot {
  text: string;
  beside?: string;
  url: string;
}

/** The state a navigation can carry. */
export interface NavigationMark {
  /** From the main menu or Quick open: the line goes. */
  mainMenu?: boolean;
  /** A linked file or recording, opened from the file of this name. */
  linkedFrom?: string;
  /** The line on top was used. */
  returning?: Spot;
}

export interface Arrival {
  data: PageData;
  /** Counts the pages, so that the same spot twice is still a new arrival. */
  number: number;
  /** Whether another page is on screen, not only other filters. */
  newPage: boolean;
  /** Another address of the page on screen: nothing scrolls and the focus stays. */
  inPlace?: boolean;
  /** The item the owner comes back to. */
  spot: Spot | null;
  /** False when this entry was last on screen before a reload, or before Runback was left. */
  sameLoad: boolean;
}

interface Left {
  url: string;
  data: PageData;
  line: WayBackLine | null;
  title: string;
  beside?: string;
  spot: Spot;
}

/**
 * Follows the navigation: which page is on screen, the line back and the spot to return to. The line
 * is kept with each entry of the browser's history, so Back brings the earlier one back.
 */
@Injectable({ providedIn: 'root' })
export class WayBack {
  private readonly router = inject(Router);

  private readonly location = inject(Location);

  private readonly pageHead = inject(PageHead);

  private readonly opening = inject(PageOpening);

  private readonly document = inject(DOCUMENT);

  private readonly windowSize = inject(WindowSize);

  private readonly shown = signal<WayBackLine | null>(null);

  /**
   * How many pages of this visit lie before the one on screen. Kept in the history, as the
   * router counts from the start again after a reload.
   */
  private readonly depth = signal(0);

  private readonly arrived = signal<Arrival>({
    data: BARE_PAGE,
    number: 0,
    newPage: false,
    spot: null,
    sameLoad: true,
  });

  readonly line = this.shown.asReadonly();

  readonly arrival = this.arrived.asReadonly();

  readonly hasEarlier = computed(() => this.depth() > 0);

  /** The router counts from the start again after a reload; this tells its numbers apart. */
  private readonly load = Math.random().toString(36).slice(2);

  private left: Left | null = null;

  private lastUsed: Pick<Spot, 'item' | 'key'> = { item: null };

  private popped = false;

  constructor() {
    // Safari doesn't focus a clicked link, so the link is noted here.
    // What opened a menu stays noted while an entry of it is chosen.
    const note = (event: Event) => {
      const target = event.target as Element | null;

      if (!target?.closest || target.closest('[role="menu"]')) {
        return;
      }

      const inMain = target.closest('main') !== null;
      const link = inMain ? target.closest('a[href]') : null;
      const card = inMain ? target.closest('[data-roving-item]') : null;

      this.lastUsed = {
        item: link?.getAttribute('href') ?? null,
        key: card?.getAttribute('data-roving-item') || undefined,
      };
    };
    const events = ['click', 'contextmenu'];

    events.forEach((name) => this.document.addEventListener(name, note, { capture: true }));
    inject(DestroyRef).onDestroy(() =>
      events.forEach((name) => this.document.removeEventListener(name, note, { capture: true })),
    );

    this.router.events.pipe(takeUntilDestroyed()).subscribe((event) => {
      if (event instanceof NavigationStart) {
        this.popped = event.navigationTrigger === 'popstate';
        this.leave();
      } else if (event instanceof NavigationEnd) {
        this.arrive(event.urlAfterRedirects);
      }
    });
  }

  /** Back to the start in one step, to the same place. */
  follow(): void {
    const line = this.shown();

    if (line) {
      const returning: Spot = { item: line.item, key: line.key, scrollY: line.scrollY };

      void this.router.navigateByUrl(line.url, { state: { returning } });
    }
  }

  private leave(): void {
    if (this.arrived().number === 0) {
      return;
    }

    const url = this.router.url;
    const heading = this.pageHead.heading();
    const spot: Spot = {
      ...this.lastUsed,
      scrollY: this.opening.scrollY(),
    };

    this.left = {
      url,
      data: this.arrived().data,
      line: this.shown(),
      title: heading?.title ?? '',
      beside: heading?.beside,
      spot,
    };
    this.lastUsed = { item: null };

    // In a step back the browser shows the other entry already.
    if (!this.popped) {
      this.keep({ spot });
    }
  }

  private arrive(url: string): void {
    const data = pageData(this.router.routerState.snapshot.root);
    const extras = this.router.currentNavigation()?.extras;
    const mark = (extras?.state ?? {}) as NavigationMark;
    const stored = (this.location.getState() ?? {}) as {
      wayBack?: WayBackLine;
      spot?: Spot;
      depth?: number;
      load?: string;
    };
    const left = this.left;

    // After a reload the entry still knows its line.
    const isKnown = this.popped || left === null;
    const isSame =
      left !== null &&
      !mark.mainMenu &&
      isSamePage(left.data, pathOf(left.url), pathOf(url), untracked(this.windowSize.phone));
    const inPlace = isSame && pathOf(left.url) !== pathOf(url);
    const line = isKnown ? (stored.wayBack ?? null) : lineFor(data, mark, left, isSame);

    const step = extras?.replaceUrl ? 0 : 1;
    const depth = isKnown ? (stored.depth ?? 0) : this.depth() + step;

    this.depth.set(depth);
    this.shown.set(line);
    this.keep({ wayBack: line, depth, load: this.load });

    this.arrived.set({
      data,
      number: this.arrived().number + 1,
      newPage: left !== null && !inPlace && pathOf(left.url) !== pathOf(url),
      inPlace,
      spot: inPlace ? null : this.popped ? (stored.spot ?? null) : (mark.returning ?? null),
      sameLoad: !this.popped || stored.load === this.load,
    });
  }

  private keep(more: {
    wayBack?: WayBackLine | null;
    spot?: Spot;
    depth?: number;
    load?: string;
  }): void {
    const state = (this.location.getState() ?? {}) as object;

    this.location.replaceState(this.location.path(true), '', {
      ...state,
      ...more,
    });
  }
}

function lineFor(
  data: PageData,
  mark: NavigationMark,
  left: Left,
  isSame: boolean,
): WayBackLine | null {
  if (mark.mainMenu || mark.returning) {
    return null;
  }

  // Filters, tabs and the other addresses of the same page.
  if (isSame) {
    return left.line;
  }

  if (!data.follows) {
    return null;
  }

  const start = { url: left.url, ...left.spot };

  if (mark.linkedFrom) {
    return { ...start, text: `Back to ${mark.linkedFrom}` };
  }

  if (left.line) {
    return left.line;
  }

  // Of a page with several addresses only those below the first lead back: an entry, not its list.
  const isFirstAddress = pathOf(left.url) === left.data.severalAddresses;

  // Going through folders is what the path above the title is for.
  if (!left.data.backTo || isFirstAddress || (left.data.folder && data.folder)) {
    return null;
  }

  const name = left.data.backTo === 'title' ? left.title : left.data.backTo;

  return { ...start, text: `Back to ${name}`, beside: left.beside };
}

function pathOf(url: string): string {
  return url.split(/[?#]/)[0];
}
