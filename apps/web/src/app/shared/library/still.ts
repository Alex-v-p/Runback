import { ChangeDetectionStrategy, Component, computed, input, linkedSignal } from '@angular/core';

import { STATES, StateKey } from '../../core/availability/states';
import { formatWatchedShare } from '../../core/format/durations';
import { Icon } from '../ui/icon';
import type { IconName } from '../ui/icon-paths';
import { StateLabel } from '../ui/state-label';
import { SIGN_ICONS } from '../ui/state-look';
import { MovingPreview } from './moving-preview';

export type MediaKind = 'video' | 'image' | 'pdf' | 'other';

const KIND_ICONS: Readonly<Record<MediaKind, IconName>> = {
  video: 'video',
  image: 'image',
  pdf: 'pdf',
  other: 'file',
};

/** These have no picture yet, only their sign. */
const WITHOUT_PICTURE: ReadonlySet<StateKey> = new Set(['stillRecording', 'notReady']);

/**
 * The 16:9 still with the label of its state at the top left, the length (or "at 1:12:36") at the
 * bottom right and the watched line at the bottom edge. A tick box is projected to the top right.
 */
@Component({
  selector: 'app-still',
  imports: [Icon, MovingPreview, StateLabel],
  template: `
    <div class="relative aspect-video overflow-hidden rounded-control" [class]="groundClasses()">
      @if (picture()) {
        <img
          class="absolute inset-0 size-full object-cover"
          alt=""
          loading="lazy"
          [src]="picture()"
          (error)="failed.set(true)"
        />
      } @else {
        <span class="absolute inset-0 flex items-center justify-center text-muted">
          <app-icon [name]="sign()" [size]="26" />
        </span>
      }

      @if (dimmed()) {
        <span class="absolute inset-0 bg-dim"></span>
      }

      @if (state(); as state) {
        <app-state-label
          class="absolute left-2 top-2 max-w-[calc(100%-(--spacing(4)))]"
          look="plate"
          [state]="state"
        />
      }

      @if (plate()) {
        <span
          class="absolute right-2 rounded-length bg-plate px-1.5 text-badge text-on-picture"
          [class]="watched() > 0 ? 'bottom-3.5' : 'bottom-2'"
        >
          {{ plate() }}
        </span>
      }

      @if (watched() > 0) {
        <span
          class="absolute inset-x-0 bottom-0 h-1.5 bg-watched-ground"
          role="img"
          [attr.aria-label]="watchedName()"
        >
          <span class="block h-full bg-watched" [style.width.%]="watched() * 100"></span>
        </span>
      }
    </div>

    <!-- Outside the clipped picture: on a narrow one the time stands above it. -->
    @if (previewOf(); as preview) {
      <app-moving-preview
        [contentId]="preview.contentId"
        [lengthMs]="preview.lengthMs"
        [holdFirst]="holdFirst()"
      />
    }

    <ng-content />
  `,
  host: { class: 'relative block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Still {
  /** The address of the thumbnail; empty when there is none. */
  readonly src = input('');

  readonly kind = input<MediaKind>('video');

  readonly state = input<StateKey | null>(null);

  readonly plate = input('');

  /** From 0 to 1. */
  readonly watched = input(0);

  /** With both, a recording gets the moving preview. */
  readonly contentId = input<string | null>(null);

  readonly lengthMs = input<number | null>(null);

  readonly holdFirst = input(false);

  protected readonly failed = linkedSignal({ source: this.src, computation: () => false });

  protected readonly picture = computed(() => {
    const state = this.state();
    const hasNone = state !== null && WITHOUT_PICTURE.has(state);

    return this.failed() || hasNone ? '' : this.src();
  });

  protected readonly sign = computed(() => {
    const state = this.state();

    return state && WITHOUT_PICTURE.has(state)
      ? SIGN_ICONS[STATES[state].sign]
      : KIND_ICONS[this.kind()];
  });

  protected readonly dimmed = computed(() => {
    const state = this.state();

    return !!this.picture() && state !== null && STATES[state].dimsPicture;
  });

  protected readonly groundClasses = computed(() =>
    this.picture() ? 'bg-side' : 'border border-line bg-surface',
  );

  protected readonly watchedName = computed(() => formatWatchedShare(this.watched(), 1));

  protected readonly previewOf = computed(() => {
    const contentId = this.contentId();
    const lengthMs = this.lengthMs();

    return this.picture() && this.kind() === 'video' && contentId && lengthMs
      ? { contentId, lengthMs }
      : null;
  });
}
