import {
  ChangeDetectionStrategy,
  Component,
  booleanAttribute,
  computed,
  input,
} from '@angular/core';

import type { StateTone } from '../../core/availability/states';
import { Icon } from './icon';
import type { IconName } from './icon-paths';
import { TONE_TEXT } from './state-look';

/**
 * In place of the content: what is going on, what still works and one next step. One pattern for an
 * empty list, a place that is away and one that is refused; each has its own words and buttons.
 */
@Component({
  selector: 'app-state-panel',
  imports: [Icon],
  template: `
    <app-icon [class]="colour()" [name]="icon()" [size]="28" />

    <div class="flex flex-col gap-1">
      @if (asTitle()) {
        <h1 class="text-panel" data-page-title tabindex="-1">
          {{ heading() }}
        </h1>
      } @else {
        <h2 class="text-panel">{{ heading() }}</h2>
      }

      @if (text()) {
        <p class="max-w-prose text-muted">{{ text() }}</p>
      }
    </div>

    <div class="flex flex-wrap gap-2 empty:hidden">
      <ng-content />
    </div>
  `,
  host: {
    class:
      'flex min-w-0 flex-col items-start gap-3.5 rounded-panel border border-line bg-surface px-6 py-7',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class StatePanel {
  readonly icon = input.required<IconName>();

  readonly heading = input.required<string>();

  readonly text = input('');

  readonly tone = input<StateTone>('muted');

  /** The panel is the whole page, so its heading is the title of the page. */
  readonly asTitle = input(false, { transform: booleanAttribute });

  protected readonly colour = computed(() => TONE_TEXT[this.tone()]);
}
