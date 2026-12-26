import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';

import { Button } from './button';
import { Icon } from './icon';

/** A value with an arrow on each side, such as "4 s later". */
@Component({
  selector: 'app-arrow-value',
  imports: [Button, Icon],
  template: `
    <button
      appButton
      type="button"
      size="small"
      class="min-w-9 px-0! phone:min-w-11"
      [attr.aria-label]="previousName()"
      [blocked]="previousBlocked()"
      (click)="stepped.emit(-1)"
    >
      <app-icon name="left" [size]="18" />
    </button>

    <span class="min-w-20 text-center text-action" role="status">{{ text() }}</span>

    <button
      appButton
      type="button"
      size="small"
      class="min-w-9 px-0! phone:min-w-11"
      [attr.aria-label]="nextName()"
      [blocked]="nextBlocked()"
      (click)="stepped.emit(1)"
    >
      <app-icon name="right" [size]="18" />
    </button>
  `,
  host: { class: 'inline-flex flex-wrap items-center gap-2' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ArrowValue {
  readonly text = input.required<string>();

  /** For example "1 second earlier". */
  readonly previousName = input.required<string>();

  readonly nextName = input.required<string>();

  readonly previousBlocked = input('');

  readonly nextBlocked = input('');

  readonly stepped = output<-1 | 1>();
}
