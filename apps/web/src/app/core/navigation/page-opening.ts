/** While the router is on its way to a page: its code, or the answer about the session. */

import { DOCUMENT } from '@angular/common';
import { DestroyRef, Signal, effect, inject, signal, untracked } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import {
  NavigationCancel,
  NavigationEnd,
  NavigationError,
  NavigationSkipped,
  NavigationStart,
  Router,
} from '@angular/router';

import { UnsavedChanges } from '../../shared/layers/unsaved';
import { GIVE_UP_AFTER_MS, LoadPhase, SHAPES_AFTER_MS, SLOW_AFTER_MS } from '../api/load';

export interface PageOpening {
  /** As for a load (rule 381); `ready` while no page is on its way. */
  readonly phase: Signal<LoadPhase>;

  /** The first page of this visit is still to come. */
  readonly first: Signal<boolean>;

  /** Try again: opens the address with a new start of the app. */
  reload(): void;
}

/** Call in an injection context. `gaveUp` gets the address after 60 seconds without the page. */
export function createPageOpening(gaveUp: (url: string) => void): PageOpening {
  const router = inject(Router);
  const unsaved = inject(UnsavedChanges);
  const view = inject(DOCUMENT).defaultView;

  const phase = signal<LoadPhase>('ready');
  const first = signal(!router.navigated);

  let address = '';
  let paused = false;
  let timers: ReturnType<typeof setTimeout>[] = [];

  function stop(): void {
    timers.forEach(clearTimeout);
    timers = [];
    phase.set('ready');
  }

  function after(milliseconds: number, run: () => void): void {
    if (milliseconds <= 0) {
      run();
    } else {
      timers.push(setTimeout(run, milliseconds));
    }
  }

  function begin(): void {
    stop();
    phase.set('waiting');

    // The first page has been waited for since the browser asked for Runback (see `boot.js`).
    const waited = first() ? (view?.performance.now() ?? 0) : 0;

    after(SHAPES_AFTER_MS - waited, () => phase.set('shapes'));
    after(SLOW_AFTER_MS - waited, () => phase.set('slow'));
    after(GIVE_UP_AFTER_MS - waited, () => {
      stop();
      gaveUp(address);
    });
  }

  router.events.pipe(takeUntilDestroyed()).subscribe((event) => {
    if (event instanceof NavigationStart) {
      // Other filters or tabs of the page on screen leave it where it is.
      if (router.navigated && pathOf(event.url) === pathOf(router.url)) {
        return;
      }

      address = event.url;
      paused = false;
      begin();
    } else if (event instanceof NavigationEnd || event instanceof NavigationSkipped) {
      first.set(false);
      stop();
    } else if (event instanceof NavigationCancel || event instanceof NavigationError) {
      stop();
    }
  });

  // While "Leave without saving?" is asked, the page it is about stays.
  effect(() => {
    const asking = unsaved.question() !== null;

    untracked(() => {
      if (asking && phase() !== 'ready') {
        paused = true;
        stop();
      } else if (!asking && paused) {
        paused = false;

        if (router.currentNavigation()) {
          begin();
        }
      }
    });
  });

  inject(DestroyRef).onDestroy(stop);

  return {
    phase: phase.asReadonly(),
    first: first.asReadonly(),
    reload: () => view?.location.assign(address),
  };
}

function pathOf(url: string): string {
  return url.split(/[?#]/)[0];
}
