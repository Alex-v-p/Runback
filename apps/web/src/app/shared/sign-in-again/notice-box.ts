import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { Icon } from '../ui/icon';
import type { IconName } from '../ui/icon-paths';

export type NoticeTone = 'info' | 'ok' | 'pause';

const LOOKS: Readonly<Record<NoticeTone, { icon: IconName; colour: string; ground: string }>> = {
  info: { icon: 'info', colour: 'text-accent', ground: 'bg-accentsoft' },
  ok: { icon: 'check', colour: 'text-ok', ground: 'bg-oksoft' },
  pause: { icon: 'clock', colour: 'text-warn', ground: 'bg-warnsoft' },
};

/** The box above a form before sign-in: what happened and what now. */
@Component({
  selector: 'app-notice-box',
  imports: [Icon],
  template: `
    <app-icon class="shrink-0 pt-0.5" [class]="look().colour" [name]="look().icon" [size]="18" />

    <div class="min-w-0 flex-1">
      <div class="text-body font-semibold">{{ heading() }}</div>

      <div class="text-control text-muted">
        {{ text() }}

        <ng-content />
      </div>
    </div>
  `,
  host: { '[class]': 'classes()' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class NoticeBox {
  readonly tone = input<NoticeTone>('info');

  readonly heading = input.required<string>();

  readonly text = input('');

  protected readonly look = computed(() => LOOKS[this.tone()]);

  protected readonly classes = computed(
    () => `flex items-start gap-3 rounded-control px-3.5 py-3 wrap-anywhere ${this.look().ground}`,
  );
}
