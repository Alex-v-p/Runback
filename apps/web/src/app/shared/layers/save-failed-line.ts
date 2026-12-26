import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';

import { Button } from '../ui/button';
import { Icon } from '../ui/icon';

/** The red line above the buttons of a dialog, sheet or form (rule 379). */
@Component({
  selector: 'app-save-failed-line',
  imports: [Button, Icon],
  template: `
    <span class="flex min-w-0 flex-1 gap-2">
      <app-icon name="alert" [size]="18" />

      <span>{{ text() }}</span>
    </span>

    @if (withDetails()) {
      <button appButton="quiet" type="button" size="small" (click)="detailsAsked.emit()">
        See details
      </button>
    }
  `,
  host: {
    role: 'alert',
    class: 'flex items-center gap-2 text-control font-normal text-danger',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SaveFailedLine {
  readonly text = input.required<string>();

  readonly withDetails = input(true);

  readonly detailsAsked = output<void>();
}
