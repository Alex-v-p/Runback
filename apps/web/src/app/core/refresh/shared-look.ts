import { DOCUMENT } from '@angular/common';
import {
  DestroyRef,
  Injectable,
  Signal,
  computed,
  effect,
  inject,
  signal,
  untracked,
} from '@angular/core';

import { ServerStatus } from '../server/server-status';
import { SessionState } from '../session/session-state';

const LOOK_EVERY_MS = 30_000;

/** The window often reports coming to the front twice. */
const SAME_LOOK_MS = 1_000;

/** `afterChange`: a request that is already on its way may be too old to answer it. */
type Look = (afterChange: boolean) => void;

interface Part {
  look: Look;
  loadedAt?: Signal<Date | null>;
}

/**
 * The one look for changes (rule 382): every 30 seconds, when the window comes back to the front,
 * after an own action, when Runback answers again and after signing in again. The menu and the open
 * list register here.
 */
@Injectable({ providedIn: 'root' })
export class SharedLook {
  private readonly document = inject(DOCUMENT);

  private readonly serverStatus = inject(ServerStatus);

  private readonly session = inject(SessionState);

  private readonly parts = signal<ReadonlySet<Part>>(new Set());

  private lastReturn = 0;

  private wasAway = false;

  private wasSignedOut = false;

  /** How old the oldest thing on screen is; null while nothing was loaded. */
  readonly oldestLoadedAt = computed(() => {
    const times = [...this.parts()].flatMap((part) => part.loadedAt?.() ?? []);

    return times.length > 0 ? new Date(Math.min(...times.map(Number))) : null;
  });

  constructor() {
    const timer = setInterval(() => {
      // A window in the background catches up when it comes to the front.
      if (this.document.visibilityState !== 'hidden') {
        this.lookAtAll(false);
      }
    }, LOOK_EVERY_MS);

    const view = this.document.defaultView;
    const cameBack = () => this.onReturn();

    view?.addEventListener('focus', cameBack);
    this.document.addEventListener('visibilitychange', cameBack);

    effect(() => {
      const isAway = this.serverStatus.isAway();

      if (this.wasAway && !isAway) {
        untracked(() => this.lookAtAll(false));
      }

      this.wasAway = isAway;
    });

    effect(() => {
      const signedOut = this.session.signedOut();

      // What is on its way was asked for without a session.
      if (this.wasSignedOut && !signedOut) {
        untracked(() => this.lookNow());
      }

      this.wasSignedOut = signedOut;
    });

    inject(DestroyRef).onDestroy(() => {
      clearInterval(timer);
      view?.removeEventListener('focus', cameBack);
      this.document.removeEventListener('visibilitychange', cameBack);
    });
  }

  /** Returns how to stop taking part. `loadedAt` is the age of what the part shows. */
  register(look: Look, loadedAt?: Signal<Date | null>): () => void {
    const part: Part = { look, loadedAt };

    untracked(() => this.parts.update((parts) => new Set([...parts, part])));

    return () =>
      untracked(() =>
        this.parts.update((parts) => new Set([...parts].filter((each) => each !== part))),
      );
  }

  /** After an own action: looks at once, also where a request is already on its way. */
  lookNow(): void {
    this.lookAtAll(true);
  }

  private lookAtAll(afterChange: boolean): void {
    // Without a session there is nothing to see; signing in looks again.
    if (untracked(this.session.signedOut)) {
      return;
    }

    untracked(() => this.parts().forEach((part) => part.look(afterChange)));
  }

  private onReturn(): void {
    if (this.document.visibilityState === 'hidden' || Date.now() - this.lastReturn < SAME_LOOK_MS) {
      return;
    }

    this.lastReturn = Date.now();
    this.lookAtAll(false);
  }
}
