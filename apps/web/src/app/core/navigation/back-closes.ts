import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, inject } from '@angular/core';

import { WindowSize } from './window-size';

/** What the back button does to the layer on top: `false` when the layer stays open. */
export type BackPress = () => boolean;

export interface BackHandle {
  /**
   * Call when the layer closes by any other way. Returns a promise when the browser still has to
   * step back: wait for it before navigating, or the step undoes the navigation.
   */
  release(): Promise<void> | null;
}

interface Layer {
  id: number;
  back: BackPress;
}

const NOTHING_TO_UNDO: BackHandle = { release: () => null };

/**
 * On the phone the back button closes a sheet or a dialog (board S06). Each open layer has an entry
 * of its own in the browser's history, with the address of the page under it.
 */
@Injectable({ providedIn: 'root' })
export class BackCloses {
  private readonly view = inject(DOCUMENT).defaultView;

  private readonly windowSize = inject(WindowSize);

  private layers: Layer[] = [];

  private lastId = 0;

  /** Set while a step back of our own is on its way. */
  private stepped: (() => void) | null = null;

  constructor() {
    const popped = () => this.onPop();

    this.view?.addEventListener('popstate', popped);
    inject(DestroyRef).onDestroy(() => this.view?.removeEventListener('popstate', popped));
  }

  register(back: BackPress): BackHandle {
    if (!this.windowSize.phone() || !this.view) {
      return NOTHING_TO_UNDO;
    }

    const layer = { id: ++this.lastId, back };

    this.layers.push(layer);
    this.push(layer);

    return { release: () => this.release(layer) };
  }

  private push(layer: Layer): void {
    const history = this.view!.history;

    // The router's own state stays, so it sees the same page.
    history.pushState({ ...history.state, runbackLayer: layer.id }, '');
  }

  private release(layer: Layer): Promise<void> | null {
    if (!this.layers.includes(layer)) {
      return null;
    }

    this.layers = this.layers.filter((each) => each !== layer);

    // Gone already, because the back button closed it or the page has moved on.
    if (this.view!.history.state?.runbackLayer !== layer.id) {
      return null;
    }

    return new Promise((resolve) => {
      this.stepped = resolve;
      this.view!.history.back();
    });
  }

  private onPop(): void {
    if (this.stepped) {
      this.stepped();
      this.stepped = null;

      return;
    }

    const top = this.layers.at(-1);

    if (!top || this.view!.history.state?.runbackLayer === top.id) {
      return;
    }

    if (top.back()) {
      this.layers = this.layers.filter((each) => each !== top);
    } else {
      this.push(top);
    }
  }
}
