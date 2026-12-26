import { ChangeDetectionStrategy, Component, input, model } from '@angular/core';

import { RovingList } from '../../core/keyboard/roving-list';
import { Icon } from '../ui/icon';

export interface StripYear {
  value: string;
  label: string;
  /** For example "31 h", or "Can’t be reached". */
  note: string;
  /** More hours make a wider segment. */
  hours: number;
  src?: string;
  /** `away` is striped; `empty` stays visible as a gap. */
  state?: 'away' | 'empty';
}

export const ALL_YEARS = 'all';

/** One segment of real frames per year. Arrows move without choosing. */
@Component({
  selector: 'app-years-strip',
  imports: [Icon, RovingList],
  template: `
    <div class="flex gap-2.5 overflow-x-auto p-1.5" appRovingList role="group" aria-label="Years">
      @if (total()) {
        <button
          type="button"
          class="flex w-23 shrink-0 cursor-pointer flex-col gap-2 border-0 bg-transparent p-0 text-left
            text-text"
          data-roving-item
          [attr.aria-pressed]="chosen() === all"
          (click)="chosen.set(all)"
        >
          <span
            class="flex h-24 w-full items-center justify-center rounded-control bg-raised"
            [class]="chosen() === all ? ringClasses : ''"
          >
            <app-icon name="layers" [size]="24" />
          </span>

          <span class="flex flex-col pl-0.5">
            <span class="text-action" [class.text-accent]="chosen() === all">All years</span>
            <span class="text-small text-muted">{{ total() }}</span>
          </span>
        </button>
      }

      @for (year of years(); track year.value) {
        <button
          type="button"
          class="flex min-w-18 basis-0 cursor-pointer flex-col gap-2 border-0 bg-transparent p-0
            text-left text-text"
          data-roving-item
          [style.flex-grow]="year.hours || 1"
          [attr.aria-pressed]="chosen() === year.value"
          (click)="chosen.set(year.value)"
        >
          <span
            class="relative flex h-24 w-full items-center justify-center overflow-hidden rounded-control"
            [class]="pictureClasses(year)"
          >
            @if (year.state === 'away') {
              <app-icon class="text-warn" name="offline" [size]="22" />
            } @else if (year.src && year.state !== 'empty') {
              <img
                class="absolute inset-0 size-full object-cover"
                alt=""
                loading="lazy"
                [src]="year.src"
              />
            }
          </span>

          <span class="flex flex-col pl-0.5">
            <span class="text-action" [class.text-accent]="chosen() === year.value">
              {{ year.label }}
            </span>

            <span class="text-small" [class]="year.state === 'away' ? 'text-warn' : 'text-muted'">
              {{ year.note }}
            </span>
          </span>
        </button>
      }
    </div>
  `,
  host: { class: '-m-1.5 block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class YearsStrip {
  readonly years = input.required<StripYear[]>();

  /** The hours of all years, such as "120 h"; empty leaves "All years" out. */
  readonly total = input('');

  readonly chosen = model<string>(ALL_YEARS);

  protected readonly all = ALL_YEARS;

  protected readonly ringClasses = 'outline-3 outline-offset-2 outline-accent';

  protected pictureClasses(year: StripYear): string {
    const ring = this.chosen() === year.value ? ` ${this.ringClasses}` : '';

    if (year.state === 'away') {
      return `bg-[repeating-linear-gradient(135deg,var(--warnsoft)_0_--spacing(1.5),var(--surface)_--spacing(1.5)_--spacing(3))]${ring}`;
    }

    return (year.state === 'empty' ? 'border border-dashed border-edge' : 'bg-raised') + ring;
  }
}
