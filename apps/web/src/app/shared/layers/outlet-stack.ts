import { Signal, computed, signal } from '@angular/core';

export interface OutletStack {
  /** The outlet that draws now: the one of the newest open dialog, else the one of the page. */
  readonly top: Signal<object | undefined>;
  /** Returns how to take it away. */
  add(outlet: object): () => void;
}

/**
 * Menus and messages are drawn by one of several outlets. An open dialog makes everything outside
 * it unusable, so what lies over a dialog has to be drawn inside it.
 */
export function createOutletStack(): OutletStack {
  const outlets = signal<object[]>([]);

  return {
    top: computed(() => outlets().at(-1)),
    add: (outlet) => {
      outlets.update((all) => [...all, outlet]);

      return () => outlets.update((all) => all.filter((each) => each !== outlet));
    },
  };
}
