import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import { Icon } from './icon';
import type { IconName } from './icon-paths';

export type LineTone = 'ok' | 'accent' | 'warn' | 'danger';

const GROUNDS: Readonly<Record<LineTone, string>> = {
  ok: 'bg-oksoft',
  accent: 'bg-accentsoft',
  warn: 'bg-warnsoft',
  danger: 'bg-dangersoft',
};

const SIGNS: Readonly<Record<LineTone, { icon: IconName; colour: string }>> = {
  ok: { icon: 'check', colour: 'text-ok' },
  accent: { icon: 'info', colour: 'text-accent' },
  warn: { icon: 'alert', colour: 'text-warn' },
  danger: { icon: 'alert', colour: 'text-danger' },
};

/**
 * A line on the page: part of it has a problem, the rest works. It goes away when the situation
 * ends; only a line that says something finished has a cross.
 */
@Component({
  selector: 'app-page-line',
  imports: [Icon],
  template: `
    <app-icon class="self-start pt-0.5" [class]="sign().colour" [name]="sign().icon" />

    <div class="min-w-0 flex-1 basis-56">
      <!-- Only the title is read out, not the buttons or a number that counts. -->
      <div class="text-body font-semibold" role="status">{{ heading() }}</div>

      @if (text()) {
        <div class="text-control font-normal text-muted">{{ text() }}</div>
      }
    </div>

    <div class="flex flex-wrap gap-2">
      <ng-content />
    </div>

    @if (closable()) {
      <button
        type="button"
        class="inline-flex size-9 cursor-pointer items-center justify-center self-start rounded-control
          border-0 bg-transparent text-text phone:size-11"
        aria-label="Close"
        (click)="closed.emit()"
      >
        <app-icon name="x" />
      </button>
    }
  `,
  host: { '[class]': 'classes()' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class PageLine {
  readonly tone = input<LineTone>('warn');

  readonly heading = input.required<string>();

  readonly text = input('');

  readonly closable = input(false);

  readonly closed = output<void>();

  protected readonly sign = computed(() => SIGNS[this.tone()]);

  protected readonly classes = computed(
    () =>
      `flex flex-wrap items-center gap-x-4 gap-y-3 rounded-panel px-4 py-3.5 ${GROUNDS[this.tone()]}`,
  );
}
