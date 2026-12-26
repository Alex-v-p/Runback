/** The video in a small window of its own. Slice D2-P11 builds it. */

import { Injectable, signal } from '@angular/core';

export interface SmallWindowAbout {
  recordingId: string;
  name: string;
}

@Injectable({ providedIn: 'root' })
export class SmallWindow {
  /** False: "Open in a new tab" instead, and no entry in More. */
  readonly isPossible: boolean = false;

  private readonly current = signal<{ recordingId: string } | null>(null);

  readonly playing = this.current.asReadonly();

  /** False: it didn't open. */
  open(_video: HTMLVideoElement, _about: SmallWindowAbout): Promise<boolean> {
    return Promise.resolve(false);
  }

  bringBack(): void {
    // Nothing is ever in a small window until slice D2-P11.
  }
}
