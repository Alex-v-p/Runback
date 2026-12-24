import { DOCUMENT } from '@angular/common';
import { DestroyRef, Directive, ElementRef, afterNextRender, inject } from '@angular/core';

import { isTyping } from './typing';

const ITEM = '[data-roving-item]';

// `[data-roving]`: the main control of a card has no address while selecting.
const PARTS = 'a[href], button, input, [data-roving]';

/**
 * A list, grid, row of cards or years strip as one Tab stop (rule 157): the item used last, else the
 * first. Arrows, Home and End move between items without opening or choosing; Tab goes on to the
 * parts of that item and then out. Mark each item `data-roving-item`, and its main control
 * `data-roving` when the item isn't that control itself. Parts marked `data-roving-skip` are left.
 */
@Directive({
  selector: '[appRovingList]',
  host: {
    '(keydown)': 'onKey($event)',
    '(focusin)': 'onFocus($event)',
  },
})
export class RovingList {
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  private readonly document = inject(DOCUMENT);

  private current: HTMLElement | null = null;

  constructor() {
    const observer = new MutationObserver(() => this.apply());

    afterNextRender(() => {
      this.apply();
      observer.observe(this.host, { childList: true, subtree: true });
    });

    inject(DestroyRef).onDestroy(() => observer.disconnect());
  }

  protected onFocus(event: FocusEvent): void {
    const item = (event.target as HTMLElement).closest<HTMLElement>(ITEM);

    if (item && item !== this.current) {
      this.current = item;
      this.apply();
    }
  }

  protected onKey(event: KeyboardEvent): void {
    if (event.ctrlKey || event.metaKey || event.altKey || isTyping(event.target)) {
      return;
    }

    const items = this.items();
    const item = (event.target as HTMLElement).closest<HTMLElement>(ITEM);
    const from = item ? items.indexOf(item) : -1;

    if (from === -1) {
      return;
    }

    let to: number;

    switch (event.key) {
      case 'ArrowLeft':
        to = from - 1;
        break;
      case 'ArrowRight':
        to = from + 1;
        break;
      case 'ArrowUp':
        to = neighbourRow(items, from, -1);
        break;
      case 'ArrowDown':
        to = neighbourRow(items, from, 1);
        break;
      case 'Home':
        to = 0;
        break;
      case 'End':
        to = items.length - 1;
        break;
      default:
        return;
    }

    event.preventDefault();

    const next = items[to];

    if (next) {
      mainOf(next).focus();
    }
  }

  private items(): HTMLElement[] {
    return [...this.host.querySelectorAll<HTMLElement>(ITEM)];
  }

  private apply(): void {
    const items = this.items();
    const stop = this.current && items.includes(this.current) ? this.current : items[0];

    for (const item of items) {
      const parts = [...item.querySelectorAll<HTMLElement>(PARTS)];

      if (item.matches(PARTS)) {
        parts.push(item);
      }

      for (const part of parts) {
        if (!part.hasAttribute('data-roving-skip')) {
          part.tabIndex = item === stop ? 0 : -1;
        }
      }
    }
  }
}

function mainOf(item: HTMLElement): HTMLElement {
  return item.querySelector<HTMLElement>('[data-roving]') ?? item;
}

/** The item of the row above or below that stands closest; in one column the one before or after. */
function neighbourRow(items: HTMLElement[], from: number, direction: -1 | 1): number {
  const here = items[from].getBoundingClientRect();
  let best = -1;
  let bestRow = Infinity;
  let bestAside = Infinity;

  items.forEach((item, index) => {
    const box = item.getBoundingClientRect();
    const down = (box.top - here.top) * direction;
    const aside = Math.abs(box.left - here.left);

    if (down > 1 && (down < bestRow - 1 || (down < bestRow + 1 && aside < bestAside))) {
      best = index;
      bestRow = down;
      bestAside = aside;
    }
  });

  if (best !== -1) {
    return best;
  }

  // Nothing is laid out in rows of its own, or this is the first or last row.
  const inOneRow = items.every((item) => Math.abs(item.getBoundingClientRect().top - here.top) < 1);

  return inOneRow ? from + direction : from;
}
