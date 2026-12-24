import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
  viewChild,
  viewChildren,
} from '@angular/core';

import { formatCounted } from '../../core/format/numbers';
import { WindowSize } from '../../core/navigation/window-size';
import { Button } from '../ui/button';
import { Chip } from '../ui/chip';
import { Icon } from '../ui/icon';
import { FilterGroups, FilterPanel } from './filter-panel';
import {
  FilterChip,
  ListFilters,
  clearedFilters,
  filterChips,
  normalFilters,
  sameFilters,
  shownChips,
} from './list-filters';

/**
 * Above a list: the button Filters with its number, a chip for each filter that is on, Clear all
 * and the number of results. The button opens the panel.
 */
@Component({
  selector: 'app-filter-bar',
  imports: [Button, Chip, FilterPanel, Icon],
  template: `
    <div class="flex flex-wrap items-center gap-2">
      <div class="relative" #anchor>
        <button
          #filtersButton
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
            [value]="normal()"
            [groups]="groups()"
            [results]="phone() ? draftResults() : results()"
            (changed)="changed.emit($event)"
            (drafted)="drafted.emit($event)"
            (closed)="closePanel()"
          />
        }
      </div>

      @for (chip of chips(); track chip.key; let index = $index) {
        <button
          #chipButton
          appChip
          [chosen]="true"
          [removes]="chip.words"
          (click)="remove(chip, index)"
        >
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

  /** Of the list as it is. */
  readonly results = input<number | null>(null);

  /** On the phone: of what `drafted` last said; null while it isn't counted. */
  readonly draftResults = input<number | null>(null);

  readonly changed = output<ListFilters>();

  readonly drafted = output<ListFilters>();

  private readonly document = inject(DOCUMENT);

  protected readonly phone = inject(WindowSize).phone;

  private readonly anchor = viewChild.required<ElementRef<HTMLElement>>('anchor');

  private readonly filtersButton = viewChild.required('filtersButton', { read: ElementRef });

  private readonly chipButtons = viewChildren('chipButton', { read: ElementRef });

  protected readonly open = signal(false);

  // Equal filters stay the same object, or new `groups` would undo what is chosen in the open sheet.
  protected readonly normal = computed(
    () =>
      normalFilters(
        this.value(),
        this.groups().sources.map((source) => source.value),
      ),
    { equal: sameFilters },
  );

  protected readonly chips = computed(() => {
    const names = {
      games: new Map(this.groups().games.map((game) => [game.value, game.label])),
      sources: new Map(this.groups().sources.map((source) => [source.value, source.label])),
    };

    return shownChips(this.normal(), this.groups().inFolder, names);
  });

  protected readonly resultWords = computed(() => formatCounted(this.results() ?? 0, 'result'));

  constructor() {
    // What the address says and can't be asked for is taken out of it too.
    effect(() => {
      const normal = this.normal();

      if (!sameFilters(normal, this.value())) {
        untracked(() => this.changed.emit(normal));
      }
    });
  }

  protected remove(chip: FilterChip, index: number): void {
    const left = new Set(filterChips(chip.without).map((each) => each.key));
    const next = this.chips().findIndex((each, place) => place > index && left.has(each.key));

    // Before the chip leaves the page with the focus on it.
    this.focus(this.chipButtons()[next] ?? this.filtersButton());
    this.changed.emit(chip.without);
  }

  protected clear(): void {
    this.focus(this.filtersButton());
    this.changed.emit(clearedFilters(this.normal(), this.groups().inFolder));
  }

  protected closePanel(): void {
    const active = this.document.activeElement;
    const lost = active === null || active === this.document.body;

    this.open.set(false);

    // The sheet of the phone gives the focus back itself; so does a focus that has moved on.
    if (!this.phone() && (lost || this.anchor().nativeElement.contains(active))) {
      this.focus(this.filtersButton());
    }
  }

  private focus(element: ElementRef<HTMLElement>): void {
    element.nativeElement.focus();
  }
}
