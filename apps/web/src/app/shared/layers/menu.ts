import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  afterNextRender,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { DOCUMENT, NgTemplateOutlet } from '@angular/common';

import { returnFocus } from '../../core/keyboard/focus';
import { WindowSize } from '../../core/navigation/window-size';
import { Icon } from '../ui/icon';
import type { MenuEntry, MenuRequest } from './menus';
import { MessageOutlet } from './message-outlet';

const EDGE = 8;

/**
 * The menu itself: beside what was clicked on desktop, a sheet on the phone, which is a modal
 * dialog: the page behind can't be used or read. Arrows, Home and End move, a letter moves to the
 * next entry that starts with it and never runs one.
 */
@Component({
  selector: 'app-menu',
  imports: [Icon, MessageOutlet, NgTemplateOutlet],
  templateUrl: './menu.html',
  host: {
    class: 'contents',
    '(keydown)': 'onKey($event)',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Menu {
  readonly menu = input.required<MenuRequest>();

  readonly chosen = output<string | null>();

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  private readonly document = inject(DOCUMENT);

  protected readonly place = signal({ x: 0, y: 0 });

  protected readonly phone = inject(WindowSize).phone;

  private readonly sheet = viewChild<ElementRef<HTMLDialogElement>>('sheet');

  /** Where Tab comes back to among the entries. */
  private lastEntry: HTMLElement | null = null;

  constructor() {
    let anchor: HTMLElement | null = null;

    afterNextRender(() => {
      anchor = this.menu().anchor;
      this.showSheet();
      this.position();
      this.entries()[0]?.focus();
    });

    // Closed from outside, such as by the back button of the phone.
    inject(DestroyRef).onDestroy(() => {
      if (this.hasFocus()) {
        queueMicrotask(() => returnFocus(anchor, this.document));
      }
    });
  }

  /**
   * The focus goes back first: a dialog that the chosen entry opens then knows where to return it,
   * and can still be opened from there.
   */
  protected leave(chosen: string | null): void {
    const hadFocus = this.hasFocus();

    // While the sheet is modal, nothing outside it can take the focus.
    this.sheet()?.nativeElement.close?.();

    if (hadFocus) {
      returnFocus(this.menu().anchor, this.document);
    }

    this.chosen.emit(chosen);
  }

  /** The browser asks to close the sheet, as with Back on Android. */
  protected onCancel(event: Event): void {
    event.preventDefault();
    this.leave(null);
  }

  private showSheet(): void {
    const sheet = this.sheet()?.nativeElement;

    if (!sheet) {
      return;
    }

    if (typeof sheet.showModal === 'function') {
      sheet.showModal();
    } else {
      sheet.setAttribute('open', '');
    }
  }

  protected choose(entry: MenuEntry): void {
    if (!entry.reason && !entry.blocked) {
      this.leave(entry.id);
    }
  }

  protected onKey(event: KeyboardEvent): void {
    // The sheet of the phone is a dialog: Tab goes around inside it.
    if (event.key === 'Tab' && this.phone()) {
      event.preventDefault();
      event.stopPropagation();
      this.tab(event.shiftKey ? -1 : 1);

      return;
    }

    if (event.key === 'Escape' || event.key === 'Tab') {
      // The menu is the top layer: a dialog under it stays open.
      event.preventDefault();
      event.stopPropagation();
      this.leave(null);

      return;
    }

    const entries = this.entries();
    const from = entries.indexOf(this.document.activeElement as HTMLElement);
    const count = entries.length;
    let to: number | undefined;

    switch (event.key) {
      case 'ArrowDown':
        to = (from + 1) % count;
        break;
      case 'ArrowUp':
        // From the cross, which is no entry, up is the last one.
        to = from < 0 ? count - 1 : (from - 1 + count) % count;
        break;
      case 'Home':
        to = 0;
        break;
      case 'End':
        to = count - 1;
        break;
      default:
        if (event.key.length === 1 && event.key !== ' ' && !event.ctrlKey && !event.metaKey) {
          to = nextStartingWith(entries, from, event.key.toLowerCase());
        }
    }

    if (to !== undefined) {
      event.preventDefault();
      entries[to]?.focus();
    }
  }

  /** With its ring: an entry flush with the edge counts as in view, and keeps a cut ring. */
  protected showWhole(entry: EventTarget | null): void {
    (entry as HTMLElement).scrollIntoView?.({ block: 'nearest' });
  }

  /** The cross, the entries as one stop, and the buttons of a message under them. */
  private tab(step: 1 | -1): void {
    const focused = this.document.activeElement as HTMLElement;
    const entries = this.entries();

    if (entries.includes(focused)) {
      this.lastEntry = focused;
    }

    const entry = this.lastEntry ?? entries[0];
    const stops = [...this.host.querySelectorAll<HTMLElement>('button, [href]')].filter(
      (each) => each === entry || !entries.includes(each),
    );
    const from = stops.indexOf(focused);

    stops[(from + step + stops.length) % stops.length]?.focus();
  }

  /** Not when a click elsewhere took the focus on purpose. */
  private hasFocus(): boolean {
    const focused = this.document.activeElement;

    return !focused || focused === this.document.body || this.host.contains(focused);
  }

  private entries(): HTMLElement[] {
    return [...this.host.querySelectorAll<HTMLElement>('[role^="menuitem"]')];
  }

  /** Turns to the other side of the point when there is no room. */
  private position(): void {
    const panel = this.host.querySelector<HTMLElement>('[data-panel]');
    const view = this.document.defaultView;

    if (!panel || !view) {
      return;
    }

    const anchor = this.menu().anchor.getBoundingClientRect();
    const point = this.menu().point;
    const width = panel.offsetWidth;
    const height = panel.offsetHeight;

    let x = point?.x ?? anchor.left;
    let y = point?.y ?? anchor.bottom + 4;

    if (x + width > view.innerWidth - EDGE) {
      x = (point?.x ?? anchor.right) - width;
    }

    if (y + height > view.innerHeight - EDGE) {
      y = (point?.y ?? anchor.top - 4) - height;
    }

    this.place.set({ x: Math.max(EDGE, x), y: Math.max(EDGE, y) });
  }
}

function nextStartingWith(
  entries: HTMLElement[],
  from: number,
  letter: string,
): number | undefined {
  for (let step = 1; step <= entries.length; step += 1) {
    const index = (from + step) % entries.length;

    if (entries[index].dataset['label']?.toLowerCase().startsWith(letter)) {
      return index;
    }
  }

  return undefined;
}
