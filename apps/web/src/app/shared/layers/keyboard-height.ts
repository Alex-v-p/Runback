import { DOCUMENT } from '@angular/common';
import { DestroyRef, Signal, inject, signal } from '@angular/core';

/** How many pixels the keyboard on the screen covers. Call in an injection context. */
export function keyboardHeight(): Signal<number> {
  const view = inject(DOCUMENT).defaultView;
  const visible = view?.visualViewport;
  const height = signal(0);

  if (!view || !visible) {
    return height;
  }

  const measure = () => {
    // Zooming in with two fingers makes the visible part smaller too.
    const covered = visible.scale > 1 ? 0 : view.innerHeight - visible.height - visible.offsetTop;

    height.set(Math.max(0, Math.round(covered)));
  };

  visible.addEventListener('resize', measure);
  visible.addEventListener('scroll', measure);

  inject(DestroyRef).onDestroy(() => {
    visible.removeEventListener('resize', measure);
    visible.removeEventListener('scroll', measure);
  });

  return height.asReadonly();
}
