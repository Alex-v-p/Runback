import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  afterRenderEffect,
  inject,
  viewChild,
} from '@angular/core';

import { returnFocus } from '../../core/keyboard/focus';
import { hasOpenLayer, isTyping } from '../../core/keyboard/typing';
import { Announcer } from '../../core/messages/announcer';
import { Message, Messages } from '../../core/messages/messages';
import { Icon } from '../ui/icon';

/**
 * The messages at the bottom left, and what a screen reader hears. F8 goes to the newest, Esc closes
 * it, Ctrl Z does its Undo. A frame or selection bar lifts them with `--below-messages`.
 */
@Component({
  selector: 'app-message-outlet',
  imports: [Icon],
  templateUrl: './message-outlet.html',
  host: {
    '(document:keydown)': 'onKey($event)',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class MessageOutlet {
  protected readonly messages = inject(Messages);

  protected readonly announcer = inject(Announcer);

  private readonly document = inject(DOCUMENT);

  private readonly list = viewChild.required<ElementRef<HTMLElement>>('list');

  /** Where the focus was before it came into a message. */
  private cameFrom: Element | null = null;

  constructor() {
    let newest = 0;

    // A popover lies above an open dialog; showing it again puts it on top of a newer one.
    afterRenderEffect(() => {
      const id = this.messages.messages()[0]?.id ?? 0;
      const list = this.list().nativeElement;

      if (id > newest && typeof list.showPopover === 'function') {
        if (list.matches(':popover-open')) {
          list.hidePopover();
        }

        list.showPopover();
      }

      newest = Math.max(newest, id);
    });
  }

  protected press(message: Message, label: string): void {
    const hadFocus = this.hasFocus();

    this.messages.press(message.id, label);
    this.restore(message, hadFocus);
  }

  protected close(message: Message): void {
    const hadFocus = this.hasFocus();

    this.messages.close(message.id);
    this.restore(message, hadFocus);
  }

  protected onFocusOut(event: FocusEvent, message: Message): void {
    const box = event.currentTarget as HTMLElement;

    if (!box.contains(event.relatedTarget as Node | null)) {
      this.messages.release(message.id, 'focus');
    }
  }

  protected onFocusIn(event: FocusEvent, message: Message): void {
    const from = event.relatedTarget as Element | null;

    if (from && !this.list().nativeElement.contains(from)) {
      this.cameFrom = from;
    }

    this.messages.hold(message.id, 'focus');
  }

  protected onKey(event: KeyboardEvent): void {
    if (event.defaultPrevented) {
      return;
    }

    if (event.key === 'F8') {
      event.preventDefault();
      this.focusNext();

      return;
    }

    const isUndo = (event.ctrlKey || event.metaKey) && !event.shiftKey && event.key === 'z';

    if (isUndo && !isTyping(event.target) && !hasOpenLayer(this.document)) {
      if (this.messages.undoNewest()) {
        event.preventDefault();
      }
    }
  }

  protected onEscape(event: Event, message: Message): void {
    event.preventDefault();
    this.close(message);
  }

  private focusNext(): void {
    const boxes = [...this.list().nativeElement.querySelectorAll<HTMLElement>('[data-message]')];

    if (boxes.length === 0) {
      return;
    }

    const current = boxes.findIndex((box) => box.contains(this.document.activeElement));

    if (current === -1) {
      this.cameFrom = this.document.activeElement;
    }

    boxes[(current + 1) % boxes.length].focus();
  }

  private hasFocus(): boolean {
    return this.list().nativeElement.contains(this.document.activeElement);
  }

  private restore(message: Message, hadFocus: boolean): void {
    if (hadFocus) {
      returnFocus(message.about?.() ?? this.cameFrom, this.document);
    }
  }
}
