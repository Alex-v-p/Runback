import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  afterNextRender,
  effect,
  inject,
  input,
  signal,
  untracked,
} from '@angular/core';

import { shortenName } from '../../core/format/names';

/**
 * A name in at most two lines: where it is longer, its middle becomes "…" and start, number and
 * ending stay. The full name is on hover and is what a screen reader hears.
 */
@Component({
  selector: 'app-file-name',
  template: `
    <span aria-hidden="true">{{ shown() }}</span>

    <span class="sr-only">{{ name() }}</span>
  `,
  host: {
    class: 'block min-w-0 wrap-anywhere',
    '[attr.title]': 'shown() === name() ? null : name()',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FileName {
  readonly name = input.required<string>();

  readonly lines = input(2);

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  private readonly view = inject(DOCUMENT).defaultView;

  protected readonly shown = signal('');

  constructor() {
    let width = 0;

    effect(() => {
      this.name();
      untracked(() => this.fit());
    });

    afterNextRender(() => {
      this.fit();

      if (!this.view?.ResizeObserver) {
        return;
      }

      const observer = new this.view.ResizeObserver(([entry]) => {
        if (entry.contentRect.width !== width) {
          width = entry.contentRect.width;
          this.fit();
        }
      });

      observer.observe(this.host);
      this.destroy.onDestroy(() => observer.disconnect());
    });
  }

  private readonly destroy = inject(DestroyRef);

  /** Tries shorter names until the text fits, by halving. */
  private fit(): void {
    const name = this.name();
    const text = this.host.firstElementChild as HTMLElement | null;

    if (!text || !this.view) {
      this.shown.set(name);

      return;
    }

    const lineHeight = parseFloat(this.view.getComputedStyle(this.host).lineHeight) || 0;
    const fits = (candidate: string) => {
      text.textContent = candidate;

      return this.host.scrollHeight <= lineHeight * this.lines() + 1;
    };

    let best = name;

    // Without a layout nothing can be measured, and the name stays whole.
    if (lineHeight > 0 && !fits(name)) {
      let low = 8;
      let high = Array.from(name).length - 1;

      best = shortenName(name, low);

      while (low <= high) {
        const middle = Math.floor((low + high) / 2);
        const candidate = shortenName(name, middle);

        if (fits(candidate)) {
          best = candidate;
          low = middle + 1;
        } else {
          high = middle - 1;
        }
      }
    }

    text.textContent = best;
    this.shown.set(best);
  }
}
