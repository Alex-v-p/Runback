import { NgTemplateOutlet } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  afterNextRender,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  signal,
} from '@angular/core';

import { formatCounted } from '../../core/format/numbers';
import { WindowSize } from '../../core/navigation/window-size';
import { Dialog } from '../layers/dialog';
import { Button } from '../ui/button';
import { Chip } from '../ui/chip';
import { ChoiceRows } from '../ui/choice-rows';
import { Field } from '../ui/field';
import { Icon } from '../ui/icon';
import {
  KIND_LABELS,
  LENGTH_LABELS,
  ListFilters,
  RESOLUTION_LABELS,
  STATE_LABELS,
  clearedFilters,
  isDay,
  sameFilters,
  setRange,
  shownChips,
  toggleLength,
  toggleResolution,
  toggleValue,
  toggleYear,
} from './list-filters';

/** A date is taken this long after the last key, or when its field is left. */
const TYPING_PAUSE_MS = 800;

type RangeEnd = 'from' | 'to';

export interface FilterChoice {
  value: string;
  label: string;
}

/** What can narrow this list. A group with nothing to choose is left out. */
export interface FilterGroups {
  /** A folder has its kinds above the list and no group for sources. */
  inFolder?: boolean;
  /** A game page has no group for games. */
  onGame?: boolean;
  games: FilterChoice[];
  /** Old to new. */
  years: string[];
  sources: FilterChoice[];
  hasVideos: boolean;
  /** Videos or images. */
  hasPictures: boolean;
}

/**
 * The filter panel: on desktop it applies each choice at once, on the phone it is a sheet that
 * applies with its button and drops the choices when closed.
 */
@Component({
  selector: 'app-filter-panel',
  imports: [Button, Chip, ChoiceRows, Dialog, Field, Icon, NgTemplateOutlet],
  templateUrl: './filter-panel.html',
  host: {
    class: 'contents',
    '(keydown.escape)': 'onEscape($event)',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FilterPanel {
  readonly value = input.required<ListFilters>();

  readonly groups = input.required<FilterGroups>();

  /** Of the list as it would be; null while it isn't counted. */
  readonly results = input<number | null>(null);

  readonly changed = output<ListFilters>();

  /** On the phone: what is chosen but not applied yet, for counting. */
  readonly drafted = output<ListFilters>();

  readonly closed = output<void>();

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  protected readonly phone = inject(WindowSize).phone;

  protected readonly draft = linkedSignal(() => this.value());

  protected readonly gamesOpen = signal(false);

  protected readonly gameWords = signal('');

  private readonly ranged = computed(() => this.value().from !== null || this.value().to !== null);

  /** The owner's own choice: a range opens the fields and never closes them. */
  protected readonly rangeOpen = linkedSignal<boolean, boolean>({
    source: this.ranged,
    computation: (ranged, previous) => ranged || (previous?.value ?? false),
  });

  protected readonly from = linkedSignal(() => this.value().from ?? '');

  protected readonly to = linkedSignal(() => this.value().to ?? '');

  protected readonly endBeforeStart = computed(
    () => !!this.from() && !!this.to() && this.to() < this.from(),
  );

  protected readonly anyOn = computed(
    () => shownChips(this.draft(), this.groups().inFolder).length > 0,
  );

  /** What stands in a date field and wasn't taken yet. */
  private readonly typedDays: Partial<Record<RangeEnd, string>> = {};

  private readonly dayTimers: Partial<Record<RangeEnd, ReturnType<typeof setTimeout>>> = {};

  protected readonly gameRows = computed(() => {
    const words = this.gameWords().trim().toLowerCase();

    return this.groups()
      .games.filter((game) => game.label.toLowerCase().includes(words))
      .map((game) => ({ value: game.value, title: game.label }));
  });

  protected readonly gameName = computed(() => {
    const chosen = this.draft().game;
    const names = this.groups().games.filter((game) => chosen.includes(game.value));

    return names.map((game) => game.label).join(', ') || 'Any game';
  });

  protected readonly resultWords = computed(() => {
    const results = this.results();

    if (results === null) {
      return 'Show results';
    }

    return results === 0 ? 'No results' : `Show ${formatCounted(results, 'result')}`;
  });

  protected readonly kinds = Object.entries(KIND_LABELS);

  protected readonly lengths = entries(LENGTH_LABELS);

  protected readonly resolutions = entries(RESOLUTION_LABELS);

  protected readonly states = entries(STATE_LABELS);

  protected readonly formatCounted = formatCounted;

  constructor() {
    afterNextRender(() => {
      if (this.phone()) {
        // So that the sheet's button counts what is chosen as it opens.
        this.drafted.emit(this.draft());
      } else {
        this.host.querySelector<HTMLElement>('[data-panel] button')?.focus();
      }
    });

    inject(DestroyRef).onDestroy(() => Object.values(this.dayTimers).forEach(clearTimeout));
  }

  protected choose(next: ListFilters): void {
    this.draft.set(next);

    if (this.phone()) {
      this.drafted.emit(next);
    } else {
      this.changed.emit(next);
    }
  }

  protected kind(value: string): void {
    this.choose({ ...this.draft(), kind: toggleValue(this.draft().kind, value) });
  }

  protected year(value: string): void {
    this.choose(toggleYear(this.draft(), value));
  }

  protected length(value: (typeof this.lengths)[number][0]): void {
    this.choose(toggleLength(this.draft(), value));
  }

  protected resolution(value: (typeof this.resolutions)[number][0]): void {
    this.choose(toggleResolution(this.draft(), value));
  }

  protected source(value: string): void {
    this.choose({ ...this.draft(), source: toggleValue(this.draft().source, value) });
  }

  protected state(value: (typeof this.states)[number][0]): void {
    this.choose({ ...this.draft(), state: toggleValue(this.draft().state, value) });
  }

  protected games(chosen: string[]): void {
    this.choose({ ...this.draft(), game: chosen });
  }

  protected typedDay(end: RangeEnd, event: Event): void {
    const day = (event.target as HTMLInputElement).value;

    this.typedDays[end] = day;
    clearTimeout(this.dayTimers[end]);

    // An emptied field may be one that is being retyped, so that waits until it is left.
    if (isDay(day)) {
      this.dayTimers[end] = setTimeout(() => this.takeDay(end), TYPING_PAUSE_MS);
    }
  }

  protected takeDay(end: RangeEnd): void {
    const day = this.typedDays[end];

    clearTimeout(this.dayTimers[end]);

    if (day === undefined || (day !== '' && !isDay(day))) {
      return;
    }

    delete this.typedDays[end];
    (end === 'from' ? this.from : this.to).set(day);

    // While the end is before the start the list stays as it was.
    if (!this.endBeforeStart()) {
      this.choose(setRange(this.draft(), this.from() || null, this.to() || null));
    }
  }

  protected clearAll(): void {
    // Its button leaves the page with the focus on it.
    this.host.querySelector<HTMLElement>(this.phone() ? '[data-show]' : '[data-heading]')?.focus();

    this.forgetDays();
    this.from.set('');
    this.to.set('');
    this.choose(clearedFilters(this.draft(), this.groups().inFolder));
  }

  protected show(): void {
    this.takeDays();

    // The same filters again would only add a step to the browser's history.
    if (!sameFilters(this.draft(), this.value())) {
      this.changed.emit(this.draft());
    }

    this.closed.emit();
  }

  /** The cross, Esc and a click beside the desktop panel. */
  protected close(): void {
    this.takeDays();
    this.closed.emit();
  }

  protected onEscape(event: Event): void {
    if (!this.phone()) {
      event.preventDefault();
      this.close();
    }
  }

  /** Tab out of the desktop panel closes it, rather than walk the page under its click catcher. */
  protected onFocusOut(event: FocusEvent): void {
    const panel = event.currentTarget as HTMLElement;

    if (event.relatedTarget instanceof Node && !panel.contains(event.relatedTarget)) {
      // The focus is on its way; the bar looks where it arrived.
      setTimeout(() => this.close());
    }
  }

  private takeDays(): void {
    this.takeDay('from');
    this.takeDay('to');
  }

  private forgetDays(): void {
    for (const end of ['from', 'to'] as const) {
      clearTimeout(this.dayTimers[end]);
      delete this.typedDays[end];
    }
  }
}

function entries<Key extends string>(labels: Partial<Record<Key, string>>): [Key, string][] {
  return Object.entries(labels) as [Key, string][];
}
