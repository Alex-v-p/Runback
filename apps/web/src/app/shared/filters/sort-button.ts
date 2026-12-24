import { ChangeDetectionStrategy, Component, inject, input, output } from '@angular/core';

import { Menus } from '../layers/menus';
import { Button } from '../ui/button';
import { Icon } from '../ui/icon';
import { SORT_LABELS, Sort, SortList, chosenSort, sortMenu } from './sort';

/** The button that shows the current order and opens the sort menu. */
@Component({
  selector: 'app-sort-button',
  imports: [Button, Icon],
  template: `
    <button appButton type="button" size="small" aria-haspopup="menu" (click)="open($event)">
      <app-icon name="sort" [size]="16" />

      {{ labels[sort().by] }}
    </button>
  `,
  host: { class: 'inline-flex' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SortButton {
  readonly list = input.required<SortList>();

  readonly sort = input.required<Sort>();

  readonly changed = output<Sort>();

  private readonly menus = inject(Menus);

  protected readonly labels = SORT_LABELS;

  protected async open(event: Event): Promise<void> {
    const chosen = await this.menus.open({
      title: 'Sort by',
      items: sortMenu(this.list(), this.sort()),
      anchor: event.currentTarget as HTMLElement,
    });

    if (chosen !== null) {
      this.changed.emit(chosenSort(this.sort(), chosen));
    }
  }
}
