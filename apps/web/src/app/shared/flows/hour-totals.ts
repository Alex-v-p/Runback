/** A total of hours, and what it leaves out or may count twice (board S08). */

import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { Address } from '../../core/addresses/addresses';
import { formatHours } from '../../core/format/durations';
import { formatCounted } from '../../core/format/numbers';

export interface HourTotals {
  recordings: number;
  totalMs: number;
  /** Possible copies that wait for an answer. */
  countedTwiceMs?: number;
  hiddenMs?: number;
  unknownLength?: number;
}

export interface TotalsWords {
  total: string;
  /** Null when there are no possible copies. */
  countedTwice: string | null;
  /** Hidden and unknown, one line of plain text. */
  leftOut: string | null;
}

const HOUR_MS = 3_600_000;

export function totalsWords({
  recordings,
  totalMs,
  countedTwiceMs = 0,
  hiddenMs = 0,
  unknownLength = 0,
}: HourTotals): TotalsWords {
  const hidden = hiddenMs > 0 && `${amount(hiddenMs)} ${isOne(hiddenMs) ? 'is' : 'are'} hidden.`;
  const unknown =
    unknownLength > 0 &&
    `${formatCounted(unknownLength, 'recording')} ${unknownLength === 1 ? 'has' : 'have'} no ` +
      'known length.';

  return {
    total: `${formatCounted(recordings, 'recording')}, ${formatHours(totalMs)}`,
    countedTwice:
      countedTwiceMs > 0 ? `Up to ${amount(countedTwiceMs)} may be counted twice` : null,
    leftOut: [hidden, unknown].filter(Boolean).join(' ') || null,
  };
}

/** Whole hours; under 1 hour in minutes. */
function amount(milliseconds: number): string {
  if (milliseconds >= HOUR_MS) {
    return formatHours(milliseconds);
  }

  return formatCounted(Math.max(1, Math.round(milliseconds / 60_000)), 'minute');
}

function isOne(milliseconds: number): boolean {
  return amount(milliseconds).startsWith('1 ');
}

/** On a game card only `total` is shown; a game and a playthrough page use all of it. */
@Component({
  selector: 'app-hour-totals',
  imports: [RouterLink],
  template: `
    <p>{{ words().total }}</p>

    @if (words().countedTwice; as twice) {
      <p>
        @if (copies(); as link) {
          <a class="text-accent" [routerLink]="link.commands" [queryParams]="link.queryParams">
            {{ twice }}
          </a>
        } @else {
          {{ twice }}
        }
      </p>
    }

    @if (words().leftOut; as leftOut) {
      <p>{{ leftOut }}</p>
    }
  `,
  host: { class: 'block text-control text-muted' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class HourTotalsLines {
  readonly totals = input.required<HourTotals>();

  /** Check-up, narrowed to this game's possible copies. */
  readonly copies = input<Address | null>(null);

  protected readonly words = computed(() => totalsWords(this.totals()));
}
