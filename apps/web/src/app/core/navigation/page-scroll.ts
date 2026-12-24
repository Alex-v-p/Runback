import { ViewportScroller } from '@angular/common';
import { Injectable, inject } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { NavigationSkipped, Router, Scroll } from '@angular/router';

import { WayBack } from './way-back';

/**
 * The scroll height after a navigation: a new page starts at the top, Back and the line on top come
 * back to where the owner was, and other filters or tabs of the same page stay where they are.
 * A part that loads more before it can be that high, such as a long list, owns the height of its
 * page and scrolls by itself.
 *
 * Needs the router's in-memory scrolling, switched to `disabled`, which remembers the heights.
 */
@Injectable({ providedIn: 'root' })
export class PageScroll {
  private readonly scroller = inject(ViewportScroller);

  private readonly wayBack = inject(WayBack);

  private readonly owners = new Set<() => boolean>();

  constructor() {
    this.scroller.setHistoryScrollRestoration('manual');

    inject(Router)
      .events.pipe(takeUntilDestroyed())
      .subscribe((event) => {
        if (event instanceof Scroll) {
          this.scroll(event);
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

  private scroll({ position, routerEvent }: Scroll): void {
    // The menu entry of the page that is on screen goes to the top, whoever owns the height.
    const isOwned =
      !(routerEvent instanceof NavigationSkipped) && [...this.owners].some((owns) => owns());

    if (isOwned) {
      return;
    }

    const height = position?.[1] ?? this.heightWithoutMemory(routerEvent);

    if (height !== null) {
      this.scroller.scrollToPosition([0, height], { behavior: 'instant' });
    }
  }

  private heightWithoutMemory(routerEvent: Scroll['routerEvent']): number | null {
    // The menu entry of the page that is on screen.
    if (routerEvent instanceof NavigationSkipped) {
      return 0;
    }

    const { newPage, number, spot } = this.wayBack.arrival();

    // After a reload a long list comes back to its height by itself.
    if (number === 1) {
      return null;
    }

    // The router forgets the heights in a reload; the entry in the history doesn't.
    return spot?.scrollY ?? (newPage ? 0 : null);
  }
}
