import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  afterRenderEffect,
  computed,
  effect,
  inject,
  signal,
  untracked,
  viewChild,
} from '@angular/core';

import { returnFocus } from '../../core/keyboard/focus';
import { hasOpenLayer, isTyping } from '../../core/keyboard/typing';
import { Announcer } from '../../core/messages/announcer';
import { Message, Messages } from '../../core/messages/messages';
import { Icon } from '../ui/icon';
import { MessageOutlets } from './message-outlets';

/**
 * The messages at the bottom left, and what a screen reader hears. F8 goes to the newest, Esc closes
 * it, Ctrl Z does its Undo. A frame or selection bar lifts them with `--below-messages`. The page
 * has one, and every dialog its own.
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

  private readonly outlets = inject(MessageOutlets);

  private readonly announcer = inject(Announcer);

  protected readonly isTop = computed(() => this.outlets.top() === this);

  /** What the two regions hold. New words only: a region that comes with words may be read out. */
  protected readonly polite = signal('');

  protected readonly urgent = signal('');

  private readonly document = inject(DOCUMENT);

  private readonly list = viewChild<ElementRef<HTMLElement>>('list');

  /** Where the focus was before it came into a message. */
  private cameFrom: Element | null = null;

  /** The last message that took the focus. */
  private withFocus: Message | null = null;

  /** A button whose dialog takes the messages along; it gets the focus back afterwards. */
  private comeBackTo: { id: number; label: string } | null = null;

  constructor() {
    inject(DestroyRef).onDestroy(this.outlets.add(this));

    effect(() => {
      if (this.isTop()) {
        this.takeWords();
      }
    });

    // Runs before the messages are drawn again, so the focus leaves one while it is still there.
    effect(() => {
      const left = new Set(this.messages.messages().map(({ id }) => id));
      const message = this.withFocus;

      if (message && !left.has(message.id) && untracked(() => this.hasFocus())) {
        this.giveFocusBack(message);
      }
    });

    let newest = 0;
    let shownList: HTMLElement | undefined;

    // A popover lies above an open dialog; showing it again puts it on top of a newer one.
    afterRenderEffect(() => {
      const id = this.messages.messages()[0]?.id ?? 0;
      const list = this.list()?.nativeElement;
      const isNew = id > newest || list !== shownList;

      if (list && isNew) {
        this.raise();
      }

      newest = Math.max(newest, id);
      shownList = list;

      if (list && this.comeBackTo) {
        this.focusAgain(list);
      }
    });
  }

  /** Puts the messages above everything that opened later, also above their own dialog. */
  raise(): void {
    const list = this.list()?.nativeElement;

    if (typeof list?.showPopover !== 'function' || this.isUnderMenu()) {
      return;
    }

    if (list.matches(':popover-open')) {
      list.hidePopover();
    }

    list.showPopover();
  }

  protected press(message: Message, label: string): void {
    const hadFocus = this.hasFocus();

    if (message.actions.some((action) => action.label === label && action.keeps)) {
      this.comeBackTo = { id: message.id, label };
    }

    this.messages.press(message.id, label);

    // One with Funny stays, and the focus with it.
    const stays = this.messages.messages().some(({ id }) => id === message.id);

    if (hadFocus && !stays) {
      this.giveFocusBack(message);
    }
  }

  protected close(message: Message): void {
    const hadFocus = this.hasFocus();

    this.messages.close(message.id);

    if (hadFocus) {
      this.giveFocusBack(message);
    }
  }

  protected onFocusOut(event: FocusEvent, message: Message): void {
    const box = event.currentTarget as HTMLElement;

    if (!box.contains(event.relatedTarget as Node | null)) {
      this.messages.release(message.id, 'focus');
    }
  }

  protected onFocusIn(event: FocusEvent, message: Message): void {
    const from = event.relatedTarget as Element | null;

    if (from && !this.list()?.nativeElement.contains(from)) {
      this.cameFrom = from;
    }

    this.withFocus = message;
    this.messages.hold(message.id, 'focus');
  }

  protected onKey(event: KeyboardEvent): void {
    if (event.defaultPrevented || !this.isTop()) {
      return;
    }

    if (event.key === 'F8') {
      event.preventDefault();

      if (!this.isUnderMenu()) {
        this.focusNext();
      }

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
    // Not the dialog in which it is drawn.
    event.stopPropagation();
    this.close(message);
  }

  /** The menu of the phone is on top of everything, also of a message that arrives now. */
  private isUnderMenu(): boolean {
    return this.document.querySelector('dialog[data-menu-sheet][open]') !== null;
  }

  private focusNext(): void {
    const list = this.list()?.nativeElement;
    const boxes = [...(list?.querySelectorAll<HTMLElement>('[data-message]') ?? [])];

    if (boxes.length === 0) {
      return;
    }

    const current = boxes.findIndex((box) => box.contains(this.document.activeElement));

    if (current === -1) {
      this.cameFrom = this.document.activeElement;
    }

    boxes[(current + 1) % boxes.length].focus();
  }

  private focusAgain(list: HTMLElement): void {
    const { id, label } = this.comeBackTo!;
    const buttons = list.querySelectorAll<HTMLElement>(`[data-message="${id}"] button`);
    const button = [...buttons].find((each) => each.textContent?.trim() === label);

    // Not while the dialog that the button opened is still there.
    if (button && !this.document.querySelector('dialog[open]')) {
      this.comeBackTo = null;
      // After the closing dialog has looked for its opener, which was drawn anew.
      setTimeout(() => button.focus());
    }
  }

  private hasFocus(): boolean {
    return this.list()?.nativeElement.contains(this.document.activeElement) ?? false;
  }

  private giveFocusBack(message: Message): void {
    this.withFocus = null;
    returnFocus(message.about?.() ?? this.cameFrom, this.document);
  }

  private takeWords(): void {
    const polite = this.announcer.polite.take();
    const urgent = this.announcer.urgent.take();

    if (polite !== null) {
      this.polite.set(polite);
    }

    if (urgent !== null) {
      this.urgent.set(urgent);
    }
  }
}
