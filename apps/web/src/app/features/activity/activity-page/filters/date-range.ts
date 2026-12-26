/** "Between two dates": two fields to type in and a month to click in. */

import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  OnInit,
  afterNextRender,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  signal,
} from '@angular/core';

import { dayKey, daysBefore } from '../../../../shared/activity-line/activity-words';
import { Dialog } from '../../../../shared/layers/dialog';
import { Button } from '../../../../shared/ui/button';
import { Field } from '../../../../shared/ui/field';
import { Icon } from '../../../../shared/ui/icon';
import { END_BEFORE_START, NOT_A_DATE, NOT_YET, dayOf, readDay, shortDay } from './date-text';

const MONTH_NAMES = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December',
];

interface Range {
  from: string;
  to: string;
}

@Component({
  selector: 'app-date-range',
  imports: [Button, Dialog, Field, Icon],
  template: `
    <app-dialog heading="Between two dates" (closed)="closed.emit()">
      <div class="flex gap-3">
        <app-field
          label="From"
          [value]="fromText()"
          (valueChange)="typed('from', $event)"
          [error]="fromError()"
          (focusout)="leave('from')"
        />

        <app-field
          label="To"
          [value]="toText()"
          (valueChange)="typed('to', $event)"
          [error]="toError()"
          (focusout)="leave('to')"
        />
      </div>

      <div class="flex items-center gap-2">
        <button
          type="button"
          class="inline-flex size-11 cursor-pointer items-center justify-center rounded-control
            border-0 bg-transparent text-text"
          aria-label="Earlier month"
          (click)="turn(-1)"
        >
          <app-icon name="left" />
        </button>

        <span class="flex-1 text-center text-heading" role="status">{{ monthTitle() }}</span>

        <button
          type="button"
          class="inline-flex size-11 cursor-pointer items-center justify-center rounded-control
            border-0 bg-transparent text-text aria-disabled:cursor-default
            aria-disabled:text-text/40"
          aria-label="Later month"
          [attr.aria-disabled]="isThisMonth()"
          (click)="turn(1)"
        >
          <app-icon name="right" />
        </button>
      </div>

      <div class="grid grid-cols-7 gap-0.5 text-center">
        @for (name of ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']; track name) {
          <span class="text-small text-muted" aria-hidden="true">{{ name }}</span>
        }

        @for (blank of blanks(); track $index) {
          <span></span>
        }

        @for (day of days(); track day.key) {
          <button
            type="button"
            class="min-h-9 cursor-pointer rounded-control border bg-transparent p-0 text-control
              text-text aria-disabled:cursor-default aria-disabled:text-text/40 phone:min-h-11"
            [class]="dayClasses(day.key)"
            [attr.data-day]="day.key"
            [attr.tabindex]="day.key === tabStop() ? 0 : -1"
            [attr.aria-label]="day.name"
            [attr.aria-disabled]="day.key > today ? true : null"
            [attr.aria-pressed]="day.key === chosen().from || day.key === chosen().to"
            (click)="pick(day.key)"
            (keydown)="move($event, day.key)"
          >
            {{ day.date }}
          </button>
        }
      </div>

      <ng-container buttons>
        <button appButton type="button" size="dialog" (click)="cancel()">
          {{ sheet() ? 'Clear' : 'Cancel' }}
        </button>

        <button appButton="primary" type="button" size="dialog" [off]="!usable()" (click)="apply()">
          {{ sheet() ? 'Done' : 'Apply' }}
        </button>
      </ng-container>
    </app-dialog>
  `,
  host: { class: 'contents' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DateRange implements OnInit {
  readonly from = input('');

  readonly to = input('');

  /** In the sheet of the phone: Clear and Done, and nothing applies yet. */
  readonly sheet = input(false);

  readonly applied = output<Range>();

  /** Clear, on the phone. */
  readonly cleared = output<void>();

  readonly closed = output<void>();

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  private readonly injector = inject(Injector);

  protected readonly today = dayKey(new Date());

  protected readonly fromText = linkedSignal(() => shortDay(this.from()));

  protected readonly toText = linkedSignal(() => shortDay(this.to()));

  /** The words of a wrong field appear once it is left. */
  private readonly left = signal({ from: false, to: false });

  protected readonly chosen = computed<Range>(() => ({
    from: readDay(this.fromText(), this.today) ?? '',
    to: readDay(this.toText(), this.today) ?? '',
  }));

  private readonly problems = computed(() => ({
    from: this.problemOf(this.fromText()),
    to: this.problemOf(this.toText()) || this.orderProblem(),
  }));

  protected readonly fromError = computed(() => (this.left().from ? this.problems().from : ''));

  protected readonly toError = computed(() => {
    const { from, to } = this.left();

    if (to) {
      return this.problems().to;
    }

    // Changing From alone can turn the order round, and Apply must not be grey without a reason.
    return from ? this.orderProblem() : '';
  });

  protected readonly usable = computed(() => {
    const { from, to } = this.problems();
    const empty = !this.fromText().trim() && !this.toText().trim();

    return !empty && !from && !to;
  });

  /** The month on screen, as its first day. */
  private readonly month = signal(`${this.today.slice(0, 7)}-01`);

  /** The day the arrows are on. */
  private readonly focused = signal('');

  protected readonly monthTitle = computed(() => {
    const [year, month] = this.month().split('-').map(Number);

    return `${MONTH_NAMES[month - 1]} ${year}`;
  });

  protected readonly isThisMonth = computed(() => this.month() >= `${this.today.slice(0, 7)}-01`);

  protected readonly blanks = computed(() =>
    Array.from({ length: (new Date(this.month()).getUTCDay() + 6) % 7 }),
  );

  protected readonly days = computed(() => {
    const [year, month] = this.month().split('-').map(Number);
    const length = new Date(Date.UTC(year, month, 0)).getUTCDate();

    return Array.from({ length }, (_, index) => ({
      key: dayOf(year, month, index + 1)!,
      date: index + 1,
      name: `${index + 1} ${MONTH_NAMES[month - 1]} ${year}`,
    }));
  });

  protected readonly tabStop = computed(() => {
    const month = this.month().slice(0, 7);
    const wanted = [this.focused(), this.chosen().from, this.today];

    return wanted.find((day) => day.startsWith(month)) ?? this.month();
  });

  ngOnInit(): void {
    const shown = this.to() || this.from() || this.today;

    this.month.set(`${shown.slice(0, 7)}-01`);
  }

  protected typed(end: keyof Range, text: string): void {
    (end === 'from' ? this.fromText : this.toText).set(text);
  }

  protected leave(end: keyof Range): void {
    this.left.update((left) => ({ ...left, [end]: true }));
  }

  /** The first click sets From, the second To; with both filled it starts again. */
  protected pick(day: string): void {
    if (day > this.today) {
      return;
    }

    const { from, to } = this.chosen();

    if (!from || to || day < from) {
      this.fromText.set(shortDay(day));
      this.toText.set('');
    } else {
      this.toText.set(shortDay(day));
    }

    this.focused.set(day);
  }

  protected turn(step: number): void {
    if (step > 0 && this.isThisMonth()) {
      return;
    }

    const [year, month] = this.month().split('-').map(Number);

    this.month.set(new Date(Date.UTC(year, month - 1 + step, 1)).toISOString().slice(0, 10));
  }

  protected move(event: KeyboardEvent, day: string): void {
    const weekday = (new Date(day).getUTCDay() + 6) % 7;
    const steps: Partial<Record<string, number>> = {
      ArrowLeft: -1,
      ArrowRight: 1,
      ArrowUp: -7,
      ArrowDown: 7,
      Home: -weekday,
      End: 6 - weekday,
    };
    let next: string;

    if (event.key === 'PageUp' || event.key === 'PageDown') {
      this.turn(event.key === 'PageUp' ? -1 : 1);
      next = `${this.month().slice(0, 7)}-01`;
    } else if (steps[event.key] !== undefined) {
      next = daysBefore(day, -steps[event.key]!);
    } else {
      return;
    }

    event.preventDefault();

    if (next > this.today) {
      return;
    }

    this.month.set(`${next.slice(0, 7)}-01`);
    this.focused.set(next);

    afterNextRender(() => this.host.querySelector<HTMLElement>(`[data-day="${next}"]`)?.focus(), {
      injector: this.injector,
    });
  }

  protected dayClasses(day: string): string {
    const { from, to } = this.chosen();

    if (day === from || day === to) {
      return 'border-accent bg-accent text-bg';
    }

    if (from && to && day > from && day < to) {
      return 'border-transparent bg-accentsoft';
    }

    return day === this.today ? 'border-accent' : 'border-transparent';
  }

  protected cancel(): void {
    if (this.sheet()) {
      this.cleared.emit();
    }

    this.closed.emit();
  }

  protected apply(): void {
    this.applied.emit(this.chosen());
    this.closed.emit();
  }

  private problemOf(text: string): string {
    if (!text.trim()) {
      return '';
    }

    const day = readDay(text, this.today);

    if (day === null) {
      return NOT_A_DATE;
    }

    return day > this.today ? NOT_YET : '';
  }

  private orderProblem(): string {
    const { from, to } = this.chosen();

    return from && to && to < from ? END_BEFORE_START : '';
  }
}
