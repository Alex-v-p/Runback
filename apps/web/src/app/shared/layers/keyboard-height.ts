import { DOCUMENT } from '@angular/common';
import { DestroyRef, Signal, inject, signal } from '@angular/core';

export interface KeyboardRoom {
  /** How many pixels the keyboard on the screen covers. */
  keyboard: Signal<number>;
  /** How high the window is above the keyboard, in pixels. */
  above: Signal<number>;
}

/** Call in an injection context. */
export function keyboardRoom(): KeyboardRoom {
  const view = inject(DOCUMENT).defaultView;
  const visible = view?.visualViewport;
  const keyboard = signal(0);
  const above = signal(view?.innerHeight ?? 0);

  if (!view || !visible) {
    return { keyboard, above };
  }

  const measure = () => {
    // Zooming in with two fingers makes the visible part smaller too.
    const covered = visible.scale > 1 ? 0 : view.innerHeight - visible.height - visible.offsetTop;

    keyboard.set(Math.max(0, Math.round(covered)));
    above.set(view.innerHeight - keyboard());
  };

  measure();
  visible.addEventListener('resize', measure);
  visible.addEventListener('scroll', measure);

  inject(DestroyRef).onDestroy(() => {
    visible.removeEventListener('resize', measure);
    visible.removeEventListener('scroll', measure);
  });

  return { keyboard: keyboard.asReadonly(), above: above.asReadonly() };
}
