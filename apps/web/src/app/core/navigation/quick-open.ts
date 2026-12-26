import { DOCUMENT } from '@angular/common';
import { Injectable, inject } from '@angular/core';
import { Router } from '@angular/router';

import { addresses } from '../addresses/addresses';

/**
 * The one way to Quick open. The layer itself registers here when it is built; until then the
 * search box, or the search page, takes its place.
 */
@Injectable({ providedIn: 'root' })
export class QuickOpen {
  private readonly document = inject(DOCUMENT);

  private readonly router = inject(Router);

  private layer: (() => void) | null = null;

  register(open: () => void): void {
    this.layer = open;
  }

  open(): void {
    if (this.layer) {
      this.layer();
    } else {
      this.toSearch();
    }
  }

  /** "/": the search box, and Quick open on the pages that have none (rule 77). */
  toSearchBox(): void {
    const box = this.searchBox();

    if (box) {
      box.focus();
    } else {
      this.open();
    }
  }

  private toSearch(): void {
    const box = this.searchBox();

    if (box) {
      box.focus();
    } else {
      void this.router.navigate(addresses.search().commands);
    }
  }

  private searchBox(): HTMLElement | null {
    return this.document.querySelector<HTMLElement>('[data-search-box]');
  }
}
