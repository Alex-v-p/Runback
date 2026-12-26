import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, Signal, inject, signal } from '@angular/core';

// The same widths as the `phone` and `wide` variants in theme.css (rule 82).
const PHONE = '(width < 768px), (height < 500px)';

const WIDE = '(width >= 1200px) and (height >= 500px)';

/** For what CSS can't decide: which menu is in the page, and what a key or the back button does. */
@Injectable({ providedIn: 'root' })
export class WindowSize {
  private readonly view = inject(DOCUMENT).defaultView;

  private readonly destroyRef = inject(DestroyRef);

  readonly phone = this.matches(PHONE, false);

  /** From 1200 px the menu has its full width. */
  readonly wide = this.matches(WIDE, true);

  private matches(query: string, otherwise: boolean): Signal<boolean> {
    const media = this.view?.matchMedia?.(query);
    const matches = signal(media?.matches ?? otherwise);
    const changed = (event: MediaQueryListEvent) => matches.set(event.matches);

    media?.addEventListener('change', changed);
    this.destroyRef.onDestroy(() => media?.removeEventListener('change', changed));

    return matches.asReadonly();
  }
}
