import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, effect, inject, untracked } from '@angular/core';

import { ServerStatus } from '../server/server-status';

const LOOK_EVERY_MS = 30_000;

/** The window often reports coming to the front twice. */
const SAME_LOOK_MS = 1_000;

type Look = () => void;

/**
 * The one look for changes (rule 382): every 30 seconds, when the window comes back to the front,
 * after an own action and when Runback answers again. The menu and the open list register here.
 */
@Injectable({ providedIn: 'root' })
export class SharedLook {
  private readonly document = inject(DOCUMENT);

  private readonly serverStatus = inject(ServerStatus);

  private readonly looks = new Set<Look>();

  private lastReturn = 0;

  private wasAway = false;

  constructor() {
    const timer = setInterval(() => {
      // A window in the background catches up when it comes to the front.
      if (this.document.visibilityState !== 'hidden') {
        this.lookNow();
      }
    }, LOOK_EVERY_MS);

    const view = this.document.defaultView;
    const cameBack = () => this.onReturn();

    view?.addEventListener('focus', cameBack);
    this.document.addEventListener('visibilitychange', cameBack);

    effect(() => {
      const isAway = this.serverStatus.isAway();

      if (this.wasAway && !isAway) {
        untracked(() => this.lookNow());
      }

      this.wasAway = isAway;
    });

    inject(DestroyRef).onDestroy(() => {
      clearInterval(timer);
      view?.removeEventListener('focus', cameBack);
      this.document.removeEventListener('visibilitychange', cameBack);
    });
  }

  /** Returns how to stop taking part. */
  register(look: Look): () => void {
    this.looks.add(look);

    return () => this.looks.delete(look);
  }

  lookNow(): void {
    this.looks.forEach((look) => look());
  }

  private onReturn(): void {
    if (this.document.visibilityState === 'hidden' || Date.now() - this.lastReturn < SAME_LOOK_MS) {
      return;
    }

    this.lastReturn = Date.now();
    this.lookNow();
  }
}
