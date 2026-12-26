/**
 * The search and filters above the list: chips with menus on a desktop; on the phone three quick
 * chips and a sheet with everything.
 */

import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  computed,
  effect,
  inject,
  input,
  linkedSignal,
  output,
  signal,
} from '@angular/core';

import type { ActivityQuery } from '../../../../core/addresses/addresses';
import { shortenName } from '../../../../core/format/names';
import { Announcer } from '../../../../core/messages/announcer';
import { WindowSize } from '../../../../core/navigation/window-size';
import { Button } from '../../../../shared/ui/button';
import { Chip } from '../../../../shared/ui/chip';
import { Icon } from '../../../../shared/ui/icon';
import { ACTORS, KINDS, PERIODS, RESULTS, filterCount, rangeOf } from '../activity-query';
import { AnythingSearch, Thing } from './anything-search';
import { DateRange } from './date-range';
import { rangeWords } from './date-text';
import { FilterMenu } from './filter-menu';
import { FilterSheet } from './filter-sheet';
import { MenuChoice, MenuChoices } from './menu-choices';

const TYPING_PAUSE_MS = 300;

/** The number of entries is read out this long after the last change (Y3). */
const COUNT_READ_AFTER_MS = 1_000;

/** A longer name loses its middle on a chip (Y1). */
const CHIP_NAME_LENGTH = 24;

const BETWEEN = 'between';

interface QuickChip {
  words: string;
  on: boolean;
  patch: Partial<ActivityQuery>;
}

@Component({
  selector: 'app-activity-filters',
  imports: [AnythingSearch, Button, Chip, DateRange, FilterMenu, FilterSheet, Icon, MenuChoices],
  templateUrl: './activity-filters.html',
  host: { class: 'flex flex-col gap-3' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ActivityFilters {
  readonly query = input.required<ActivityQuery>();

  /** The name of the thing in `about`. */
  readonly aboutName = input('');

  /** How many lines fit; null while the server doesn't say. */
  readonly total = input<number | null>(null);

  readonly narrowed = input(false);

  /** `replace`: words being typed add no step to the browser's history. */
  readonly changed = output<{ patch: Partial<ActivityQuery>; replace: boolean }>();

  readonly cleared = output<void>();

  /** The thing that was picked, so that its chip has a name before a line arrives. */
  readonly picked = output<Thing>();

  protected readonly phone = inject(WindowSize).phone;

  private readonly announcer = inject(Announcer);

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  protected readonly datesOpen = signal(false);

  protected readonly sheetOpen = signal(false);

  private pause: ReturnType<typeof setTimeout> | undefined;

  // The address holds the words without the space that is still being typed after them.
  protected readonly typed = linkedSignal<string, string>({
    source: () => this.query().q ?? '',
    computation: (words, previous) =>
      previous && previous.value.trim() === words ? previous.value : words,
  });

  protected readonly count = computed(() => filterCount(this.query()));

  /** On the phone each value is a chip of its own, and Filters counts them. */
  protected readonly chipCount = computed(() => {
    const { when, kind = [], about, who, result = [] } = this.query();

    return [when, about, who].filter(Boolean).length + kind.length + result.length;
  });

  protected readonly chipName = computed(() => shortenName(this.aboutName(), CHIP_NAME_LENGTH));

  protected readonly times: MenuChoice[] = [
    { value: '', label: 'Any time' },
    ...PERIODS.map(([value, label]) => ({ value, label })),
    { value: BETWEEN, label: 'Between two dates…' },
  ];

  protected readonly actors: MenuChoice[] = [
    { value: '', label: 'Anyone' },
    ...ACTORS.map(([value, label]) => ({ value, label })),
  ];

  protected readonly kinds: MenuChoice[] = KINDS.map(([value, label]) => ({ value, label }));

  protected readonly results: MenuChoice[] = RESULTS.map(([value, label]) => ({ value, label }));

  protected readonly range = computed(() => rangeOf(this.query().when));

  protected readonly whenChosen = computed(() => {
    const { from, to } = this.range();

    return from || to ? BETWEEN : (this.query().when ?? '');
  });

  protected readonly whenWords = computed(() => {
    const { from, to } = this.range();

    if (from || to) {
      return rangeWords(from, to);
    }

    return PERIODS.find(([value]) => value === this.query().when)?.[1] ?? '';
  });

  protected readonly whoWords = computed(
    () => ACTORS.find(([value]) => value === this.query().who)?.[1] ?? '',
  );

  protected readonly kindWords = computed(() => chosenWords(this.query().kind, KINDS, 'kinds'));

  protected readonly resultWords = computed(() =>
    chosenWords(this.query().result, RESULTS, 'results'),
  );

  protected readonly thing = computed<Thing | null>(() => {
    const { about } = this.query();

    return about ? { about, name: this.aboutName() } : null;
  });

  /** On the phone: You, Failed and Last 7 days, a tap switches each on and off. */
  protected readonly quickChips = computed<QuickChip[]>(() => {
    const { who, when, result = [] } = this.query();
    const failed = result.includes('failed');
    const others = result.filter((each) => each !== 'failed');

    return [
      { words: 'You', on: who === 'you', patch: { who: who === 'you' ? undefined : 'you' } },
      {
        words: 'Failed',
        on: failed,
        patch: { result: failed ? others : [...result, 'failed'] },
      },
      {
        words: 'Last 7 days',
        on: when === '7d',
        patch: { when: when === '7d' ? undefined : '7d' },
      },
    ];
  });

  /** The other filters of the phone, each with a cross. */
  protected readonly otherChips = computed(() => {
    const { when, who, kind, about, result = [] } = this.query();
    const chips: { words: string; patch: Partial<ActivityQuery> }[] = [];

    if (when && when !== '7d') {
      chips.push({ words: this.whenWords(), patch: { when: undefined } });
    }

    for (const value of kind ?? []) {
      chips.push({
        words: chosenWords([value], KINDS, 'kinds'),
        patch: { kind: (kind ?? []).filter((each) => each !== value) },
      });
    }

    if (about) {
      chips.push({ words: this.chipName(), patch: { about: undefined } });
    }

    if (who === 'runback') {
      chips.push({ words: 'Runback', patch: { who: undefined } });
    }

    for (const value of result.filter((each) => each !== 'failed')) {
      chips.push({
        words: chosenWords([value], RESULTS, 'results'),
        patch: { result: result.filter((each) => each !== value) },
      });
    }

    return chips;
  });

  protected readonly countWords = computed(() => {
    const total = this.total();

    if (total === null) {
      return '';
    }

    return total === 1 ? '1 entry' : `${total.toLocaleString('en-GB')} entries`;
  });

  constructor() {
    effect((onCleanup) => {
      const words = this.countWords();

      if (words) {
        const timer = setTimeout(() => this.announcer.say(words), COUNT_READ_AFTER_MS);

        onCleanup(() => clearTimeout(timer));
      }
    });

    inject(DestroyRef).onDestroy(() => clearTimeout(this.pause));
  }

  /** Clear all leaves with the last filter, so the focus goes to the search field first. */
  protected clearAll(): void {
    this.host.querySelector('input')?.focus();
    this.cleared.emit();
  }

  /** A chip of the phone leaves with its filter: the focus goes to the one beside it. */
  protected takeOff(event: Event, patch: Partial<ActivityQuery>): void {
    const chip = event.currentTarget as HTMLElement;
    const beside = chip.nextElementSibling ?? chip.previousElementSibling;

    (beside as HTMLElement | null)?.focus();
    this.change(patch);
  }

  /** Arrows move between the chips (Y3). */
  protected moveBetweenChips(event: KeyboardEvent): void {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    const chips = [...this.host.querySelectorAll<HTMLElement>('[data-chip]')];
    const next = chips[chips.indexOf(event.target as HTMLElement) + (step ?? 0)];

    if (step && next && chips.includes(event.target as HTMLElement)) {
      event.preventDefault();
      next.focus();
    }
  }

  protected change(patch: Partial<ActivityQuery>): void {
    this.changed.emit({ patch, replace: false });
  }

  protected type(words: string): void {
    this.typed.set(words);
    clearTimeout(this.pause);

    // One letter: the list stays as it was.
    if (words.trim().length !== 1) {
      this.pause = setTimeout(() => this.search(words), TYPING_PAUSE_MS);
    }
  }

  protected emptyWords(field: HTMLInputElement): void {
    this.typed.set('');
    clearTimeout(this.pause);
    this.search('');
    field.focus();
  }

  protected chooseTime(value: string): void {
    if (value === BETWEEN) {
      this.datesOpen.set(true);
    } else {
      this.change({ when: value || undefined });
    }
  }

  protected chooseWho(value: string): void {
    this.change({ who: value === 'you' || value === 'runback' ? value : undefined });
  }

  protected toggleYou(): void {
    this.change({ who: this.query().who === 'you' ? undefined : 'you' });
  }

  protected applyRange({ from, to }: { from: string; to: string }): void {
    this.change({ when: `${from}..${to}` });
  }

  protected pick(thing: Thing): void {
    this.picked.emit(thing);
    this.change({ about: thing.about });
  }

  private search(words: string): void {
    const q = words.trim() || undefined;

    if (q !== this.query().q) {
      this.changed.emit({ patch: { q }, replace: true });
    }
  }
}

/** The name of the one choice, or "2 kinds". */
function chosenWords(
  chosen: readonly string[] | undefined,
  known: readonly (readonly [string, string])[],
  many: string,
): string {
  if (!chosen?.length) {
    return '';
  }

  if (chosen.length > 1) {
    return `${chosen.length} ${many}`;
  }

  return known.find(([value]) => value === chosen[0])?.[1] ?? chosen[0];
}
