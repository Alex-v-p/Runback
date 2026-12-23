import { ChangeDetectionStrategy, Component, inject } from '@angular/core';

import { Button } from '../ui/button';
import { Dialog } from './dialog';
import { UnsavedChanges } from './unsaved';

/** "Leave without saving?" for a name that was changed on the page itself. */
@Component({
  selector: 'app-leave-dialog',
  imports: [Button, Dialog],
  template: `
    @if (unsaved.question(); as question) {
      <app-dialog heading="Leave without saving?" (closed)="question.answer(false)">
        <p class="text-muted">{{ question.text.line }}</p>

        <button buttons appButton type="button" size="dialog" (click)="question.answer(true)">
          Leave
        </button>

        <button
          buttons
          appButton="primary"
          type="button"
          size="dialog"
          data-safe
          (click)="question.answer(false)"
        >
          Keep editing
        </button>
      </app-dialog>
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class LeaveDialog {
  protected readonly unsaved = inject(UnsavedChanges);
}
