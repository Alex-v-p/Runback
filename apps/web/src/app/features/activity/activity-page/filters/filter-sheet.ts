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
import { ChoiceRow, ChoiceRows } from '../../../../shared/ui/choice-rows';
import { ACTORS, KINDS, PERIODS, RESULTS, apiQuery, filterCount, rangeOf } from '../activity-query';
import { AnythingSearch, Thing } from './anything-search';
import { DateRange } from './date-range';
import { rangeWords } from './date-text';

const BETWEEN = 'between';

@Component({
  selector: 'app-filter-sheet',
  imports: [AnythingSearch, Button, ChoiceRows, DateRange, Dialog],
  template: `
    <app-dialog heading="Filters" (closed)="closed.emit()">
      <h3 class="text-control font-semibold">When</h3>

      <app-choice-rows
        label="When"
        [rows]="times()"
        [chosen]="[whenChosen()]"
        (chosenChange)="chooseTime($event[0])"
      />

      <h3 class="text-control font-semibold">Who</h3>

      <app-choice-rows
        label="Who"
        [rows]="actors"
        [chosen]="[draft().who ?? '']"
        (chosenChange)="chooseWho($event[0])"
      />

      <h3 class="text-control font-semibold">Result</h3>

      <app-choice-rows
        label="Result"
        [several]="true"
        [rows]="results"
        [chosen]="draft().result ?? []"
        (chosenChange)="choose({ result: $event })"
      />

      <h3 class="text-control font-semibold">Kind of change</h3>

      <app-choice-rows
        label="Kind of change"
        [several]="true"
        [rows]="kinds"
        [chosen]="draft().kind ?? []"
        (chosenChange)="choose({ kind: $event })"
      />

      <button
        appButton
        type="button"
        [attr.aria-expanded]="searching()"
        (click)="searching.set(!searching())"
      >
        Game, folder or file: {{ draft().about ? thingName() : 'Anything' }}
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

  protected readonly actors: ChoiceRow[] = [
    { value: '', title: 'Anyone' },
    ...ACTORS.map(([value, title]) => ({ value, title })),
  ];

  protected readonly results: ChoiceRow[] = RESULTS.map(([value, title]) => ({ value, title }));

  protected readonly kinds: ChoiceRow[] = KINDS.map(([value, title]) => ({ value, title }));

  protected readonly range = computed(() => rangeOf(this.draft().when));

  protected readonly whenChosen = computed(() => {
    const { from, to } = this.range();

    return from || to ? BETWEEN : (this.draft().when ?? '');
  });

  protected readonly times = computed<ChoiceRow[]>(() => {
    const { from, to } = this.range();

    return [
      { value: '', title: 'Any time' },
      ...PERIODS.map(([value, title]) => ({ value, title })),
      {
        value: BETWEEN,
        title: 'Between two dates…',
        line: from || to ? rangeWords(from, to) : undefined,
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
