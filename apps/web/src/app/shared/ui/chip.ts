import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { Icon } from './icon';

/**
 * A chip, 36 px high. A chip that toggles is read as pressed; one with a cross removes a filter; one
 * that opens a list gets its `aria-expanded` from the page.
 */
@Component({
  selector: 'button[appChip]',
  imports: [Icon],
  template: `
    <span><ng-content /></span>

    @if (opens()) {
      <app-icon name="down" [size]="14" />
    }

    @if (removes()) {
      <app-icon name="x" [size]="14" />
    }
  `,
  host: {
    type: 'button',
    '[class]': 'classes()',
    '[attr.aria-pressed]': 'removes() || opens() ? null : chosen()',
    '[attr.aria-haspopup]': 'opens() ? "true" : null',
    '[attr.aria-label]': 'removes() ? "Remove filter: " + removes() : null',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Chip {
  readonly chosen = input(false);

  /** The words of the filter that the cross takes away. */
  readonly removes = input('');

  readonly opens = input(false);

  protected readonly classes = computed(() => {
    const look = this.chosen()
      ? 'border-accent bg-accentsoft text-accent'
      : 'border-edge bg-transparent text-text';

    return (
      'inline-flex min-h-9 max-w-full shrink-0 cursor-pointer items-center gap-1.5 rounded-full ' +
      `border px-3.5 py-1 text-left text-control phone:min-h-11 ${look}`
    );
  });
}
