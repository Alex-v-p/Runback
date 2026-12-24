import { Injectable, computed, signal } from '@angular/core';

const GAP_PX = 8;

/** Whether a list is being ticked, which the frame needs to know. */
@Injectable({ providedIn: 'root' })
export class Selecting {
  private readonly lists = signal(0);

  private readonly barHeight = signal(0);

  /** On the phone the bar takes the place of the tabs. */
  readonly active = computed(() => this.lists() > 0);

  /** Messages stand above the bar; null without one. */
  readonly messagesAbove = computed(() =>
    this.active() && this.barHeight() > 0 ? this.barHeight() + 2 * GAP_PX : null,
  );

  /** Returns how to stop. */
  start(): () => void {
    this.lists.update((count) => count + 1);

    let stopped = false;

    return () => {
      if (!stopped) {
        stopped = true;
        this.lists.update((count) => count - 1);
      }
    };
  }

  setBarHeight(height: number): void {
    this.barHeight.set(height);
  }
}
