import { ChangeDetectionStrategy, Component, inject, input } from '@angular/core';

import { ProblemReport } from '../../core/messages/report';
import { Icon } from '../ui/icon';
import type { FormLineContent } from './form-request';

/** The red line above the button of a form; no field turns red for it. */
@Component({
  selector: 'app-form-line',
  imports: [Icon],
  template: `
    <div role="alert">
      @if (line(); as shown) {
        <div class="flex items-start gap-1.5 text-small text-danger">
          <app-icon name="alert" [size]="15" />

          <span>{{ shown.text }}</span>
        </div>
      }
    </div>

    @if (line()?.problem; as problem) {
      <button
        type="button"
        class="mt-1 min-h-9 cursor-pointer rounded-control border-0 bg-transparent text-control
          text-text underline phone:min-h-11"
        (click)="problems.show(problem)"
      >
        See details
      </button>
    }
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FormLine {
  readonly line = input<FormLineContent | null>(null);

  protected readonly problems = inject(ProblemReport);
}
