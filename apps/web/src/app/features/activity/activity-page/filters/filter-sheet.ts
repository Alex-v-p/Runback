/** Every filter on the phone. Nothing applies until its button; closing drops the choices. */

import {
  ChangeDetectionStrategy,
  Component,
  OnInit,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  signal,
} from '@angular/core';
import { Subscription } from 'rxjs';

import type { ActivityQuery } from '../../../../core/addresses/addresses';
import { ApiClient } from '../../../../core/api/api-client';
import type { components } from '../../../../core/api/generated/schema';
import { Dialog } from '../../../../shared/layers/dialog';
import { Button } from '../../../../shared/ui/button';
import { Chip } from '../../../../shared/ui/chip';
import { Icon } from '../../../../shared/ui/icon';
import { ACTORS, KINDS, PERIODS, RESULTS, apiQuery, filterCount, rangeOf } from '../activity-query';
import { AnythingSearch, Thing } from './anything-search';
import { DateRange } from './date-range';
import { rangeWords } from './date-text';

const BETWEEN = 'between';

type Known = readonly (readonly [string, string])[];

interface Group {
  name: string;
  choices: { value: string; label: string; chosen: boolean }[];
  press: (value: string) => void;
}

@Component({
  selector: 'app-filter-sheet',
  imports: [AnythingSearch, Button, Chip, DateRange, Dialog, Icon],
  template: `
    <app-dialog heading="Filters" (closed)="closed.emit()">
      @for (group of groups(); track group.name) {
        <h3 class="text-control font-semibold">{{ group.name }}</h3>

        <div class="flex flex-wrap gap-2" role="group" [attr.aria-label]="group.name">
          @for (choice of group.choices; track choice.value) {
            <button appChip [chosen]="choice.chosen" (click)="group.press(choice.value)">
              {{ choice.label }}
            </button>
          }
        </div>
      }

      <button
        type="button"
        class="flex min-h-11 w-full cursor-pointer items-center gap-3 border-0 border-t border-line
          bg-transparent p-0 text-left text-control text-text"
        [attr.aria-expanded]="searching()"
        (click)="searching.set(!searching())"
      >
        <span class="flex-1">Game, folder or file</span>

        <span class="min-w-0 text-muted wrap-anywhere">
          {{ draft().about ? thingName() : 'Anything' }}
        </span>

        <app-icon [name]="searching() ? 'up' : 'right'" [size]="16" />
      </button>

      @if (searching()) {
        <app-anything-search (picked)="pick($event)" />
      }

      <ng-container buttons>
        <button appButton type="button" size="dialog" [off]="!anyOn()" (click)="clearAll()">
          Clear all
        </button>

        <button
          appButton="primary"
          type="button"
          size="dialog"
          [off]="found() === 0"
          (click)="show()"
        >
          {{ showWords() }}
        </button>
      </ng-container>
    </app-dialog>

    @if (datesOpen()) {
      <app-date-range
        [sheet]="true"
        [from]="range().from"
        [to]="range().to"
        (applied)="choose({ when: $event.from + '..' + $event.to })"
        (cleared)="choose({ when: undefined })"
        (closed)="datesOpen.set(false)"
      />
    }
  `,
  host: { class: 'contents' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FilterSheet implements OnInit {
  readonly query = input.required<ActivityQuery>();

  readonly aboutName = input('');

  readonly picked = output<Thing>();

  readonly applied = output<Partial<ActivityQuery>>();

  readonly closed = output<void>();

  private readonly api = inject(ApiClient);

  protected readonly draft = linkedSignal(() => this.query());

  protected readonly thingName = linkedSignal(() => this.aboutName());

  protected readonly searching = signal(false);

  protected readonly datesOpen = signal(false);

  /** How many lines the choices fit; null until known, and without a filter. */
  protected readonly found = signal<number | null>(null);

  private counting: Subscription | undefined;

  protected readonly range = computed(() => rangeOf(this.draft().when));

  protected readonly whenChosen = computed(() => {
    const { from, to } = this.range();

    return from || to ? BETWEEN : (this.draft().when ?? '');
  });

  /** Every group stands open: one choice for When and Who, several for the other two. */
  protected readonly groups = computed<Group[]>(() => {
    const { who = '', result = [], kind = [] } = this.draft();
    const { from, to } = this.range();
    const times = [
      ['', 'Any time'],
      ...PERIODS,
      [BETWEEN, from || to ? rangeWords(from, to) : 'Between two dates…'],
    ] as const;

    return [
      {
        name: 'When',
        choices: choicesOf(times, [this.whenChosen()]),
        press: (value) => this.chooseTime(value),
      },
      {
        name: 'Who',
        choices: choicesOf([['', 'Anyone'], ...ACTORS], [who]),
        press: (value) => this.chooseWho(value),
      },
      {
        name: 'Result',
        choices: choicesOf(RESULTS, result),
        press: (value) => this.choose({ result: toggled(RESULTS, result, value) }),
      },
      {
        name: 'Kind of change',
        choices: choicesOf(KINDS, kind),
        press: (value) => this.choose({ kind: toggled(KINDS, kind, value) }),
      },
    ];
  });

  protected readonly anyOn = computed(() => filterCount(this.draft()) > 0);

  protected readonly showWords = computed(() => {
    const found = this.found();

    if (found === null) {
      return 'Show entries';
    }

    if (found === 0) {
      return 'No entries';
    }

    return found === 1 ? 'Show 1 entry' : `Show ${found.toLocaleString('en-GB')} entries`;
  });

  ngOnInit(): void {
    this.count();
  }

  protected choose(patch: Partial<ActivityQuery>): void {
    this.draft.update((draft) => ({ ...draft, ...patch }));
    this.count();
  }

  protected chooseTime(value: string): void {
    if (value === BETWEEN) {
      this.datesOpen.set(true);
    } else {
      this.choose({ when: value || undefined });
    }
  }

  protected chooseWho(value: string): void {
    this.choose({ who: value === 'you' || value === 'runback' ? value : undefined });
  }

  protected pick(thing: Thing): void {
    this.searching.set(false);
    this.thingName.set(thing.name);
    this.picked.emit(thing);
    this.choose({ about: thing.about });
  }

  protected clearAll(): void {
    this.choose({
      when: undefined,
      kind: undefined,
      about: undefined,
      who: undefined,
      result: undefined,
    });
  }

  protected show(): void {
    const { when, kind, about, who, result } = this.draft();

    this.applied.emit({ when, kind, about, who, result });
    this.closed.emit();
  }

  private count(): void {
    this.counting?.unsubscribe();
    this.found.set(null);

    this.counting = this.api
      .get<components['schemas']['ActivityPage']>('/activity', {
        ...apiQuery(this.draft(), new Date()),
        limit: 1,
      })
      .subscribe({
        next: (page) => this.found.set(page.total ?? null),
        // The button then reads "Show entries", and the list itself says what is wrong.
        error: () => this.found.set(null),
      });
  }
}

function choicesOf(known: Known, chosen: readonly string[]): Group['choices'] {
  return known.map(([value, label]) => ({ value, label, chosen: chosen.includes(value) }));
}

/** In the order of the menu, so that the same choices give the same address. */
function toggled(known: Known, chosen: readonly string[], value: string): string[] {
  return known.map(([each]) => each).filter((each) => (each === value) !== chosen.includes(each));
}
