import { ViewportScroller } from '@angular/common';
import { Injectable, inject, untracked } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { NavigationEnd, NavigationSkipped, NavigationStart, Router, Scroll } from '@angular/router';

import { PageOpening } from './page-opening';
import { NavigationMark, WayBack } from './way-back';

/**
 * The scroll height after a navigation: a new page starts at the top, Back and the line on top come
 * back to where the owner was, and other filters or tabs of the same page stay where they are.
 * A part that loads more before it can be that high, such as a long list, owns the height of its
 * page and scrolls by itself.
 *
 * Needs the router's in-memory scrolling, switched to `disabled`, which says when to scroll. Its own
 * heights are wrong for a page that was left while the grey shapes stood in its place.
 */
@Injectable({ providedIn: 'root' })
export class PageScroll {
  private readonly scroller = inject(ViewportScroller);

  private readonly wayBack = inject(WayBack);

  private readonly opening = inject(PageOpening);

  private readonly owners = new Set<() => boolean>();

  /** By the router's number of the navigation that opened the page. */
  private readonly heights = new Map<number, number>();

  /** The navigation that opened the page on screen. */
  private shown = 0;

  /** The one that opened the page a step of the browser goes to. */
  private steppedTo: number | null = null;

  /** The menu entry of the page on screen was used. */
  private menuAgain: NavigationSkipped | null = null;

  constructor() {
    this.scroller.setHistoryScrollRestoration('manual');

    const router = inject(Router);

    router.events.pipe(takeUntilDestroyed()).subscribe((event) => {
      if (event instanceof Scroll) {
        this.scroll(event);
      } else if (event instanceof NavigationStart) {
        this.heights.set(this.shown, this.opening.scrollY());
        this.steppedTo = event.restoredState?.navigationId ?? null;
      } else if (event instanceof NavigationEnd) {
        this.shown = event.id;
      } else if (event instanceof NavigationSkipped) {
        // Read now: when the router asks to scroll, the navigation is over.
        const mark = untracked(router.currentNavigation)?.extras.state as
          NavigationMark | undefined;

        this.menuAgain = mark?.mainMenu ? event : null;
      }
    });
  }

  /**
   * `owns` says whether the caller puts the height of the present arrival back itself. Returns how
   * to stop.
   */
  leaveTo(owns: () => boolean): () => void {
    this.owners.add(owns);

    return () => this.owners.delete(owns);
  }

  private scroll({ routerEvent }: Scroll): void {
    if (routerEvent instanceof NavigationSkipped) {
      // The same address, such as the same filters again, stays where it is. The menu entry of the
      // page on screen goes to the top, whoever owns the height.
      if (routerEvent === this.menuAgain) {
        this.scrollTo(0);
      }

      return;
    }

    // Another address of the page on screen, such as an entry beside its list.
    if (this.wayBack.arrival().inPlace) {
      return;
    }

    if ([...this.owners].some((owns) => owns())) {
      return;
    }

    // From before a reload, the router's number of this entry now belongs to another page.
    const isKnown = this.steppedTo !== null && this.wayBack.arrival().sameLoad;
    const remembered = isKnown ? this.heights.get(this.steppedTo!) : undefined;
    const height = remembered ?? this.heightWithoutMemory();

    if (height !== null) {
      this.scrollTo(height);
    }
  }

  private scrollTo(height: number): void {
    this.scroller.scrollToPosition([0, height], { behavior: 'instant' });
  }

  private heightWithoutMemory(): number | null {
    const { newPage, number, spot } = this.wayBack.arrival();

    // After a reload a long list comes back to its height by itself.
    if (number === 1) {
      return null;
    }

    // The router forgets the heights in a reload; the entry in the history doesn't.
    return spot?.scrollY ?? (newPage ? 0 : null);
  }
}
