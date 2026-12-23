import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  afterRenderEffect,
  inject,
  input,
  model,
} from '@angular/core';

import { Icon } from './icon';
import type { IconName } from './icon-paths';

export interface Choice {
  value: string;
  label: string;
  /** With a sign, only the sign shows under 360 px, and the label stays its name. */
  icon?: IconName;
}

/**
 * Tabs and choices of two or three, such as List and Grid. They stay on one line and scroll sideways
 * when there is no room, with the chosen one in view.
 */
@Component({
  selector: 'app-choices',
  imports: [Icon],
  template: `
    <div
      class="inline-flex gap-0.5 rounded-field bg-side p-0.5"
      role="group"
      [attr.aria-label]="label()"
    >
      @for (choice of choices(); track choice.value) {
        <button
          type="button"
          class="inline-flex min-h-8 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-control
            border px-3 text-control phone:min-h-11"
          [class]="
            choice.value === value()
              ? 'border-edge bg-raised font-semibold text-text'
              : 'border-transparent bg-transparent text-muted'
          "
          [attr.aria-pressed]="choice.value === value()"
          [attr.aria-label]="choice.icon ? choice.label : null"
          [attr.title]="choice.icon ? choice.label : null"
          (click)="value.set(choice.value)"
        >
          @if (choice.icon) {
            <app-icon [name]="choice.icon" [size]="16" />
          }

          <span [class]="choice.icon ? 'max-[360px]:hidden' : ''">{{ choice.label }}</span>
        </button>
      }
    </div>
  `,
  // The room around it keeps the focus ring from being cut off.
  host: { class: '-m-1.5 flex max-w-[calc(100%+--spacing(3))] overflow-x-auto p-1.5' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Choices {
  readonly choices = input.required<Choice[]>();

  readonly value = model.required<string>();

  /** The name of the group for a screen reader. */
  readonly label = input.required<string>();

  constructor() {
    const host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

    afterRenderEffect(() => {
      this.value();

      const chosen = host.querySelector('[aria-pressed="true"]');

      if (chosen) {
        scrollSideways(host, chosen);
      }
    });
  }
}

/** Only the part itself: `scrollIntoView` would scroll the page as well. */
function scrollSideways(host: HTMLElement, chosen: Element): void {
  const room = host.getBoundingClientRect();
  const item = chosen.getBoundingClientRect();

  if (item.left < room.left) {
    host.scrollLeft -= room.left - item.left;
  } else if (item.right > room.right) {
    host.scrollLeft += item.right - room.right;
  }
}
