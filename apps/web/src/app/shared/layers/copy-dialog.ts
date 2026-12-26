import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  effect,
  inject,
  viewChild,
} from '@angular/core';

import { CopiedThing, ERROR_TEXT } from '../../core/format/errors';
import { Clipboard } from '../../core/messages/clipboard';
import { Button } from '../ui/button';
import { Dialog } from './dialog';

/** "Copy this link", "…path" or "…command": the text whole and selected (S-12). */
@Component({
  selector: 'app-copy-dialog',
  imports: [Button, Dialog],
  template: `
    @if (clipboard.byHand(); as copy) {
      <app-dialog [heading]="heading(copy.thing)" (closed)="clipboard.done()">
        <label class="flex flex-col gap-3">
          <span>{{ words(copy.thing) }}</span>

          <textarea
            #text
            class="block w-full resize-none rounded-control border border-edge bg-surface p-3
              text-body text-text field-sizing-content wrap-anywhere"
            readonly
            [value]="copy.text"
          ></textarea>
        </label>

        <button buttons appButton="primary" type="button" size="dialog" (click)="clipboard.done()">
          Close
        </button>
      </app-dialog>
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class CopyDialog {
  protected readonly clipboard = inject(Clipboard);

  protected readonly words = ERROR_TEXT.copyRefused;

  private readonly text = viewChild<ElementRef<HTMLTextAreaElement>>('text');

  protected heading(thing: CopiedThing): string {
    return thing === 'details' ? 'Copy the details' : `Copy this ${thing}`;
  }

  constructor() {
    // After the dialog has taken the focus.
    effect(() => {
      const area = this.text()?.nativeElement;

      if (area) {
        setTimeout(() => {
          area.focus();
          area.select();
        });
      }
    });
  }
}
