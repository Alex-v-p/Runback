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
import { DOCUMENT } from '@angular/common';

import { returnFocus } from '../../core/keyboard/focus';
import { BackCloses } from '../../core/navigation/back-closes';
import { Button } from '../ui/button';
import { Icon } from '../ui/icon';
import { nextId } from '../ui/ids';
import { keyboardHeight } from './keyboard-height';
import { MenuOutlet } from './menu-outlet';
import { Menus } from './menus';
import { MessageOutlet } from './message-outlet';

export type DialogWidth = 'standard' | 'keys';

/**
 * A dialog on desktop, a sheet on the phone, or with `fill` a form that fills the phone. It is on
 * screen while it is in the template; `closed` asks the page to take it off. Buttons go in
 * `[buttons]`, Cancel first: the main button then stands right, on the phone on top. The title, the
 * buttons and what is in `[pinned]`, such as a picture, stay in place while the rest scrolls.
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

  private readonly document = inject(DOCUMENT);

  private readonly menus = inject(Menus);

  protected readonly id = nextId('dialog');

  protected readonly keyboard = keyboardHeight();

  protected readonly asking = signal(false);

  /** A press that started on the dimmed page, not a selection dragged out of the dialog. */
  private pressedOutside = false;

  private beforeAsking: HTMLElement | null = null;

  constructor() {
    const opener = this.document.activeElement;

    afterNextRender(() => this.open());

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
      this.beforeAsking = this.document.activeElement as HTMLElement | null;
      this.asking.set(true);
      this.focusSoon('[data-keep]');
    } else {
      this.closed.emit();

      return true;
    }

    return false;
  }

  protected keepEditing(): void {
    this.asking.set(false);
    queueMicrotask(() => this.beforeAsking?.focus());
  }

  protected leave(): void {
    this.closed.emit();
  }

  protected onEscape(event: Event): void {
    event.preventDefault();

    // Only the layer on top closes.
    if (this.menus.current()) {
      this.menus.close();
    } else {
      this.requestClose();
    }
  }

  protected onPress(event: Event): void {
    this.pressedOutside = event.target === this.box().nativeElement;
  }

  protected onClick(event: Event): void {
    if (this.pressedOutside && event.target === this.box().nativeElement) {
      this.requestClose();
    }
  }

  private open(): void {
    const box = this.box().nativeElement;

    // Traps Tab and makes the page behind unusable.
    if (typeof box.showModal === 'function') {
      box.showModal();
    } else {
      box.setAttribute('open', '');
    }

    // The first field, else the safest button: the marked one, else the first.
    const first =
      box.querySelector<HTMLElement>('[data-body] :is(input, textarea, select)') ??
      box.querySelector<HTMLElement>('[data-footer] [data-safe]') ??
      box.querySelector<HTMLElement>('[data-footer] :is(button, a)') ??
      box.querySelector<HTMLElement>('button');

    first?.focus();
  }

  private focusSoon(selector: string): void {
    setTimeout(() => this.box().nativeElement.querySelector<HTMLElement>(selector)?.focus());
  }
}
