import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, inject, signal } from '@angular/core';

import { hasOpenLayer, isTyping } from './typing';

/** One line of the list of keys. */
export interface KeyRow {
  words: string;
  /** As drawn, for example `['Ctrl', 'K']`. */
  keys: string[];
}

export interface PageKeys {
  /** The name of the page, as in "On this page: Folders". */
  page: string;
  rows: KeyRow[];
}

/**
 * The keys of Runback and the list of them. A key is written as `b`, `?` or `ctrl+k` (Cmd counts as
 * Ctrl). Keys of one letter, digit or sign can be switched off (rule 155).
 */
@Injectable({ providedIn: 'root' })
export class Shortcuts {
  private readonly document = inject(DOCUMENT);

  private readonly single = signal(true);

  private readonly page = signal<PageKeys | null>(null);

  private readonly listShown = signal(false);

  private readonly handlers = new Map<string, () => void>();

  // ASSUMPTION(BE1): kept in this tab only, as the server refuses the field.
  readonly singleKeys = this.single.asReadonly();

  readonly pageKeys = this.page.asReadonly();

  readonly listOpen = this.listShown.asReadonly();

  constructor() {
    const listen = (event: KeyboardEvent) => this.onKey(event);

    this.document.addEventListener('keydown', listen);

    inject(DestroyRef).onDestroy(() => this.document.removeEventListener('keydown', listen));

    this.on('?', () => this.showList());
  }

  /** Returns how to stop. The latest one for a key wins. */
  on(key: string, run: () => void): () => void {
    this.handlers.set(key, run);

    return () => {
      if (this.handlers.get(key) === run) {
        this.handlers.delete(key);
      }
    };
  }

  /** The keys of the page on screen, for the list. Returns how to take them off. */
  describePage(keys: PageKeys): () => void {
    this.page.set(keys);

    return () => {
      if (this.page() === keys) {
        this.page.set(null);
      }
    };
  }

  setSingleKeys(on: boolean): void {
    this.single.set(on);
  }

  showList(): void {
    this.listShown.set(true);
  }

  closeList(): void {
    this.listShown.set(false);
  }

  private onKey(event: KeyboardEvent): void {
    if (event.defaultPrevented || event.altKey || hasOpenLayer(this.document)) {
      return;
    }

    const withControl = event.ctrlKey || event.metaKey;
    const isCharacter = event.key.length === 1 && event.key !== ' ';

    // A character alone, with or without Shift.
    if (!withControl && isCharacter && (!this.single() || isTyping(event.target))) {
      return;
    }

    const key = isCharacter ? event.key.toLowerCase() : event.key;

    // In a field, Ctrl A selects its text.
    if (withControl && key === 'a' && isTyping(event.target)) {
      return;
    }
    const run = this.handlers.get(withControl ? `ctrl+${key}` : key);

    if (run) {
      event.preventDefault();
      run();
    }
  }
}
