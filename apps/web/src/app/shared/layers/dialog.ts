import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  Injector,
  afterNextRender,
  afterRenderEffect,
  computed,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { DOCUMENT } from '@angular/common';

import { returnFocus } from '../../core/keyboard/focus';
import { BackCloses } from '../../core/navigation/back-closes';
import { WindowSize } from '../../core/navigation/window-size';
import { Button } from '../ui/button';
import { Icon } from '../ui/icon';
import { nextId } from '../ui/ids';
import { keyboardRoom } from './keyboard-height';
import { MenuOutlet } from './menu-outlet';
import { Menus } from './menus';
import { MessageOutlet } from './message-outlet';

export type DialogWidth = 'standard' | 'keys';

/**
 * What a form with a picture needs on the phone: the title, the picture, 8rem of fields and two
 * buttons. With less, as above the keyboard of a small phone, the picture gives way.
 */
const ROOM_WITH_PINNED_REM = 35;

/**
 * A dialog on desktop, a sheet on the phone, or with `fill` a form that fills the phone. It is on
 * screen while it is in the template; `closed` asks the page to take it off. Buttons go in
 * `[buttons]`, Cancel first: the main button then stands right, on the phone on top. The title, the
 * buttons and what is in `[pinned]`, such as a picture, stay in place while the rest scrolls. On a
 * phone without room for all of that, `[pinned]` is hidden.
 *
 * The browser can also close it by itself, without asking: Back on Android, or Esc twice. It then
 * goes the same way as the cross, and comes back on screen when it has to stay.
 */
@Component({
  selector: 'app-dialog',
  imports: [Button, Icon, MenuOutlet, MessageOutlet],
  templateUrl: './dialog.html',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Dialog {
  readonly heading = input.required<string>();

  readonly width = input<DialogWidth>('standard');

  /** A form that fills the screen of the phone; the cross is then Cancel. */
  readonly fill = input(false);

  /** While it saves, the cross, Esc and `requestClose` wait. The page greys its own Cancel. */
  readonly busy = input(false);

  /** Something was typed or a box was ticked: closing asks first. Never for passwords and codes. */
  readonly dirty = input(false);

  /** For example "The changes to this bookmark are not saved." */
  readonly unsaved = input('Your changes are not saved.');

  readonly closed = output<void>();

  private readonly box = viewChild.required<ElementRef<HTMLDialogElement>>('box');

  private readonly body = viewChild.required<ElementRef<HTMLElement>>('body');

  private readonly messageOutlet = viewChild.required(MessageOutlet);

  private readonly document = inject(DOCUMENT);

  private readonly injector = inject(Injector);

  private readonly menus = inject(Menus);

  private readonly phone = inject(WindowSize).phone;

  private readonly room = keyboardRoom();

  protected readonly id = nextId('dialog');

  protected readonly keyboard = this.room.keyboard;

  protected readonly hasRoomForPinned = computed(
    () => !this.phone() || this.room.above() >= ROOM_WITH_PINNED_REM * this.rootFontSize(),
  );

  protected readonly asking = signal(false);

  /** A press that started on the dimmed page, not a selection dragged out of the dialog. */
  private pressedOutside = false;

  /** The last thing in the dialog with the focus, which the browser takes away when it closes. */
  private lastFocused: HTMLElement | null = null;

  private beforeAsking: HTMLElement | null = null;

  constructor() {
    const opener = this.document.activeElement;

    afterNextRender(() => this.open());

    // The keyboard makes the form lower after the browser has scrolled to the field.
    afterRenderEffect(() => {
      this.room.above();
      this.scrollToFocus();
    });

    const backHandle = inject(BackCloses).register(() => this.requestClose());

    inject(DestroyRef).onDestroy(() => {
      backHandle.release();

      // After the dialog has left the page, or the browser puts the focus somewhere else.
      queueMicrotask(() => returnFocus(opener, this.document));
    });
  }

  /**
   * Esc, the cross, Cancel, a click outside and the back button of the phone. False when the dialog
   * stays: it saves, or it asks about what was typed.
   */
  requestClose(): boolean {
    if (this.busy()) {
      return false;
    }

    if (this.asking()) {
      this.keepEditing();
    } else if (this.dirty()) {
      this.beforeAsking = this.lastFocused;
      this.asking.set(true);
      this.focusAfterRender(() =>
        this.box().nativeElement.querySelector<HTMLElement>('[data-keep]'),
      );
    } else {
      this.closed.emit();

      return true;
    }

    return false;
  }

  protected keepEditing(): void {
    this.asking.set(false);
    this.focusAfterRender(() => this.beforeAsking);
  }

  protected leave(): void {
    this.closed.emit();
  }

  protected onEscape(event: Event): void {
    event.preventDefault();
    this.closeTop();
  }

  protected onCancel(event: Event): void {
    // That of a file field comes through here too. One that can't be stopped is followed by `close`.
    if (event.target === this.box().nativeElement && event.cancelable) {
      this.onEscape(event);
    }
  }

  /** The browser closed the dialog by itself, but it is still in the template. */
  protected onBrowserClosed(): void {
    const box = this.box().nativeElement;

    if (box.open) {
      return;
    }

    const wasAsking = this.asking();
    const focused = this.menus.current()?.anchor ?? this.lastFocused;

    if (this.closeTop()) {
      return;
    }

    this.showModal();
    this.messageOutlet().raise();

    // A question that comes or goes moves the focus by itself.
    if (this.asking() === wasAsking) {
      this.focusAfterRender(() => focused);
    }
  }

  protected onFocusIn(event: Event): void {
    this.lastFocused = event.target as HTMLElement;
  }

  protected onPress(event: Event): void {
    this.pressedOutside = event.target === this.box().nativeElement;
  }

  protected onClick(event: Event): void {
    if (this.pressedOutside && event.target === this.box().nativeElement) {
      this.requestClose();
    }
  }

  /** Only the layer on top closes. True when that is the dialog. */
  private closeTop(): boolean {
    if (this.menus.current()) {
      this.menus.close();

      return false;
    }

    return this.requestClose();
  }

  private open(): void {
    const box = this.box().nativeElement;

    this.showModal();

    // The first field, else the safest button: the marked one, else the first.
    const first =
      box.querySelector<HTMLElement>('[data-body] :is(input, textarea, select)') ??
      box.querySelector<HTMLElement>('[data-footer] [data-safe]') ??
      box.querySelector<HTMLElement>('[data-footer] :is(button, a)') ??
      box.querySelector<HTMLElement>('button');

    first?.focus();
  }

  private showModal(): void {
    const box = this.box().nativeElement;

    // Traps Tab and makes the page behind unusable.
    if (typeof box.showModal === 'function') {
      box.showModal();
    } else {
      box.setAttribute('open', '');
    }
  }

  /** What is hidden until the next render can't take the focus before it. */
  private focusAfterRender(target: () => HTMLElement | null): void {
    afterNextRender(() => target()?.focus(), { injector: this.injector });
  }

  private scrollToFocus(): void {
    const focused = this.document.activeElement;

    if (focused && this.body().nativeElement.contains(focused)) {
      focused.scrollIntoView?.({ block: 'nearest' });
    }
  }

  private rootFontSize(): number {
    const view = this.document.defaultView;

    return parseFloat(view?.getComputedStyle(this.document.documentElement).fontSize ?? '') || 16;
  }
}
