import { ChangeDetectionStrategy, Component, computed, input, output, signal } from '@angular/core';

import { formatCounted } from '../../core/format/numbers';
import { Button } from '../ui/button';
import { Chip } from '../ui/chip';
import { Icon } from '../ui/icon';
import { FilterGroups, FilterPanel } from './filter-panel';
import { ListFilters, clearedFilters, filterChips } from './list-filters';

/**
 * Above a list: the button Filters with its number, a chip for each filter that is on, Clear all
 * and the number of results. The button opens the panel.
 */
@Component({
  selector: 'app-filter-bar',
  imports: [Button, Chip, FilterPanel, Icon],
  template: `
    <div class="flex flex-wrap items-center gap-2">
      <div class="relative">
        <button
          appButton
          type="button"
          size="small"
          aria-haspopup="dialog"
          [attr.aria-expanded]="open()"
          (click)="open.set(!open())"
        >
          <app-icon name="filter" [size]="16" />

          {{ chips().length > 0 ? 'Filters, ' + chips().length : 'Filters' }}
        </button>

        @if (open()) {
          <app-filter-panel
            [value]="value()"
            [groups]="groups()"
            [results]="results()"
            (changed)="changed.emit($event)"
            (drafted)="drafted.emit($event)"
            (closed)="open.set(false)"
          />
        }
      </div>

      @for (chip of chips(); track chip.key) {
        <button appChip [chosen]="true" [removes]="chip.words" (click)="changed.emit(chip.without)">
          {{ chip.words }}
        </button>
      }

      @if (chips().length > 0) {
        <button appButton="quiet" type="button" size="small" (click)="clear()">Clear all</button>

        @if (results() !== null) {
          <span class="text-small text-muted">{{ resultWords() }}</span>
        }
      }
    </div>
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FilterBar {
  readonly value = input.required<ListFilters>();

  readonly groups = input.required<FilterGroups>();

  readonly results = input<number | null>(null);

  readonly changed = output<ListFilters>();

  readonly drafted = output<ListFilters>();

  protected readonly open = signal(false);

  /** In a folder the kind stands in its own row above the list and never counts. */
  protected readonly chips = computed(() => {
    const inFolder = this.groups().inFolder;
    const names = {
      games: new Map(this.groups().games.map((game) => [game.value, game.label])),
      sources: new Map(this.groups().sources.map((source) => [source.value, source.label])),
    };

    return filterChips(this.value(), names).filter(
      (chip) => !inFolder || !chip.key.startsWith('kind:'),
    );
  });

  protected readonly resultWords = computed(() => formatCounted(this.results() ?? 0, 'result'));

  protected clear(): void {
    this.changed.emit(clearedFilters(this.value(), this.groups().inFolder));
  }
}
