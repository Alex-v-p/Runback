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
import { DOCUMENT } from '@angular/common';

import { formatCount } from '../../core/format/numbers';
import { Button } from '../ui/button';
import { Icon } from '../ui/icon';
import { PartFailedLine } from '../ui/part-failed-line';
import { ShapeKind, Shapes } from '../ui/shapes';
import type { LongList } from './long-list';

/** Stands after a long list: loads the next part when it comes near, and says where it ends. */
@Component({
  selector: 'app-long-list-end',
  imports: [Button, Icon, PartFailedLine, Shapes],
  template: `
    @if (list().moreFailed()) {
      <app-part-failed-line [text]="failedText()" (tryAgain)="list().tryAgain()" />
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
        <app-shapes [kind]="shapes()" />
      }
    } @else if (list().allCount(); as count) {
      <p class="py-4 text-center text-muted">That’s all {{ formatCount(count) }}.</p>
    }
  `,
  host: { class: 'block min-h-px' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class LongListEnd {
  readonly list = input.required<LongList<unknown>>();

  readonly shapes = input<ShapeKind>('rows');

  /** What is listed, in the plural, for "The next files couldn’t be loaded." */
  readonly many = input('files');

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  private readonly near = signal(false);

  protected readonly formatCount = formatCount;

  protected readonly failedText = computed(() => `The next ${this.many()} couldn’t be loaded.`);

  constructor() {
    const view = inject(DOCUMENT).defaultView;
    const destroy = inject(DestroyRef);

    afterNextRender(() => {
      if (!view?.IntersectionObserver) {
        return;
      }

      const observer = new view.IntersectionObserver(
        ([entry]) => this.near.set(entry.isIntersecting),
        // Ahead of the end, so scrolling rarely has to wait.
        { rootMargin: '400px' },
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
