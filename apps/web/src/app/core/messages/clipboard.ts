import { DOCUMENT } from '@angular/common';
import { Injectable, inject, signal } from '@angular/core';

import type { CopiedThing } from '../format/errors';

export interface CopyByHand {
  text: string;
  thing: CopiedThing;
}

/** Copying a link, path or command, also when the browser refuses (S-12). */
@Injectable({ providedIn: 'root' })
export class Clipboard {
  private readonly document = inject(DOCUMENT);

  private readonly waiting = signal<CopyByHand | null>(null);

  /** What the dialog "Copy this link" shows; null while it is closed. */
  readonly byHand = this.waiting.asReadonly();

  /** Returns false when the dialog has to take over. */
  async copy(text: string, thing: CopiedThing): Promise<boolean> {
    const copied = await this.copyQuietly(text);

    if (!copied) {
      this.waiting.set({ text, thing });
    }

    return copied;
  }

  /** Without the dialog, for text that is on screen already. */
  async copyQuietly(text: string): Promise<boolean> {
    try {
      // Missing on a page that is served over plain HTTP.
      const clipboard = this.document.defaultView?.navigator.clipboard;

      if (clipboard) {
        await clipboard.writeText(text);

        return true;
      }
    } catch {
      // Refused: the owner copies it by hand.
    }

    return false;
  }

  done(): void {
    this.waiting.set(null);
  }
}
