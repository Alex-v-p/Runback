/** Stands after the lines: loads earlier days when they come near, and says where the list ends. */

import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  afterNextRender,
  computed,
  effect,
  inject,
  input,
  signal,
} from '@angular/core';

import { formatCounted } from '../../../core/format/numbers';
import type { LongList } from '../../../shared/long-list/long-list';
import { Button } from '../../../shared/ui/button';
import { Icon } from '../../../shared/ui/icon';
import { PartFailedLine } from '../../../shared/ui/part-failed-line';
import { Shapes } from '../../../shared/ui/shapes';

@Component({
  selector: 'app-activity-end',
  imports: [Button, Icon, PartFailedLine, Shapes],
  template: `
    @if (list().moreFailed()) {
      <app-part-failed-line
        class="py-4"
        text="Earlier days couldn’t be loaded."
        (tryAgain)="list().tryAgain()"
      />
    } @else if (list().loadingMore()) {
      @if (list().morePhase() === 'slow') {
        <div class="my-4 flex flex-wrap items-center gap-x-3 gap-y-2 text-muted">
          <span class="flex-1" role="status">This takes longer than usual.</span>

          <button appButton type="button" size="small" (click)="list().tryAgain()">
            <app-icon name="refresh" [size]="18" />
            Try again
          </button>
        </div>
      }

      @if (list().morePhase() !== 'waiting') {
        <p class="flex items-center gap-2 py-4 text-control text-muted">
          <app-icon name="clock" [size]="16" />
          Loading earlier days
        </p>

        <app-shapes kind="rows" [count]="2" />
      }
    } @else if (atEnd()) {
      <p class="py-4 text-control text-muted">{{ endWords() }}</p>
    }
  `,
  host: { class: 'block min-h-px' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ActivityEnd {
  readonly list = input.required<LongList<unknown>>();

  /** Whether a search or filter is on. */
  readonly narrowed = input(false);

  /** How many lines fit; null while the server doesn't say. */
  readonly total = input<number | null>(null);

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  private readonly near = signal(false);

  protected readonly atEnd = computed(
    () => !this.list().hasMore() && this.list().items().length > 0,
  );

  protected readonly endWords = computed(() => {
    // Without a filter everything is loaded at the end, so the lines can be counted.
    const narrowed = this.narrowed();
    const all = narrowed ? this.total() : this.list().items().length;

    if (all === null || this.list().newCount() > 0) {
      return 'That’s all.';
    }

    const counted = formatCounted(all, 'entry', 'entries');

    return narrowed ? `That’s all ${counted} that fit.` : `That’s all ${counted}.`;
  });

  constructor() {
    const view = inject(DOCUMENT).defaultView;
    const destroy = inject(DestroyRef);

    afterNextRender(() => {
      if (!view?.IntersectionObserver) {
        return;
      }

      const observer = new view.IntersectionObserver(
        ([entry]) => this.near.set(entry.isIntersecting),
        { rootMargin: '800px' },
      );

      observer.observe(this.host);
      destroy.onDestroy(() => observer.disconnect());
    });

    // Also again after a part, when the end is still in view.
    effect(() => {
      if (this.near() && this.list().hasMore() && !this.list().loadingMore()) {
        this.list().loadMore();
      }
    });
  }
}
