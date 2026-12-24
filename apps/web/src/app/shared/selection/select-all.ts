import { ChangeDetectionStrategy, Component, input } from '@angular/core';

import { TickBox } from '../ui/tick-box';
import type { SelectableItem, Selection } from './selection';

/** The box above a list while it is being ticked. The phone has it in the bar. */
@Component({
  selector: 'app-select-all',
  imports: [TickBox],
  template: `
    @if (selection().active()) {
      <app-tick-box
        [checked]="selection().all()"
        [label]="selection().allLabel()"
        (ticked)="selection().toggleAll()"
      />

      <span class="text-control" aria-hidden="true">{{ selection().allLabel() }}</span>
    }
  `,
  host: { class: 'flex items-center gap-1.5 phone:hidden' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SelectAll {
  readonly selection = input.required<Selection<SelectableItem>>();
}
