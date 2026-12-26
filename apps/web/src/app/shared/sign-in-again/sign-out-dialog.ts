import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';

import { Dialog } from '../layers/dialog';
import type { DialogPart } from '../layers/shared-dialog';
import { Button } from '../ui/button';

/** Stay has the cursor; Stay, the cross and Esc change nothing (A4). */
@Component({
  selector: 'app-sign-out-dialog',
  imports: [Button, Dialog],
  template: `
    <app-dialog heading="Sign out without saving?" (closed)="answered.emit(null)">
      <p class="m-0 text-muted wrap-anywhere">{{ request() }}</p>

      <button buttons appButton type="button" size="dialog" data-safe (click)="answered.emit(null)">
        Stay
      </button>

      <button buttons appButton="primary" type="button" size="dialog" (click)="answered.emit(true)">
        Sign out
      </button>
    </app-dialog>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SignOutDialog implements DialogPart<string, true> {
  /** The line about the text that isn't saved. */
  readonly request = input.required<string>();

  readonly answered = output<true | null>();
}
