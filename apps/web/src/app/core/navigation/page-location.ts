import { LocationChangeListener, PathLocationStrategy } from '@angular/common';
import { Injectable, inject } from '@angular/core';

import { BackCloses } from './back-closes';

/**
 * The browser's address and history as the router sees them: without the entries that layers have
 * on the phone. The router would take a step between those for a navigation, which cancels the one
 * under way and scrolls to the top.
 */
@Injectable()
export class PageLocation extends PathLocationStrategy {
  private readonly backCloses = inject(BackCloses);

  override onPopState(listener: LocationChangeListener): void {
    super.onPopState((event) => {
      if (!this.backCloses.isOwnStep(event)) {
        // `BackCloses` may have brought the state of this entry up to date.
        listener({ type: event.type, state: this.getState() });
      }
    });
  }

  override pushState(state: unknown, _title: string, url: string, query: string): void {
    this.backCloses.pushPage(state, this.externalUrl(url, query));
  }

  override replaceState(state: unknown, _title: string, url: string, query: string): void {
    this.backCloses.replacePage(state, this.externalUrl(url, query));
  }

  /** Only used by the router, when a step of the browser was refused. */
  override historyGo(steps = 0): void {
    this.backCloses.returnToPage(steps);
  }

  private externalUrl(url: string, query: string): string {
    const search = query && !query.startsWith('?') ? `?${query}` : query;

    return this.prepareExternalUrl(url + search);
  }
}
