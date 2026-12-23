import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import { Icon } from './icon';

/** `mixed`: some of what is under it is ticked. */
export type TickState = boolean | 'mixed';

/** The one tick box: 22 px in an area of 32 px, on the phone 44. Never the browser's own box. */
@Component({
  selector: 'app-tick-box',
  imports: [Icon],
  template: `
    <button
      type="button"
      role="checkbox"
      class="inline-flex size-8 cursor-pointer items-center justify-center rounded-control border-0
        bg-transparent p-0 phone:size-11"
      [class.ring-on-picture]="onPicture()"
      [attr.aria-checked]="checked()"
      [attr.aria-label]="label()"
      (click)="ticked.emit(checked() !== true)"
    >
      <span
        class="inline-flex size-5.5 items-center justify-center rounded-tick border-2"
        [class]="boxClasses()"
      >
        @if (checked() === 'mixed') {
          <span class="h-0.5 w-2.5 bg-current"></span>
        } @else if (checked()) {
          <app-icon name="check" [size]="15" />
        }
      </span>
    </button>
  `,
  host: { class: 'inline-flex shrink-0' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class TickBox {
  readonly checked = input.required<TickState>();

  readonly label = input.required<string>();

  readonly onPicture = input(false);

  /** What it should be after the press; a mixed box becomes ticked. */
  readonly ticked = output<boolean>();

  protected readonly boxClasses = computed(() => {
    if (this.checked() !== false) {
      return 'border-accent bg-accent text-bg';
    }

    return this.onPicture() ? 'border-on-picture bg-plate-label' : 'border-edge bg-transparent';
  });
}
