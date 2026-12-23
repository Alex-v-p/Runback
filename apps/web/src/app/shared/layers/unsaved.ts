import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, inject, signal } from '@angular/core';
import { CanDeactivateFn } from '@angular/router';

export interface UnsavedText {
  /** For example "The name “First coal train” is not saved." */
  line: string;
  /** Puts the old text back. */
  discard: () => void;
}

/**
 * Names of one line that were changed on a card, a row or in Rename (rule 54). Whatever leads away
 * asks `mayLeave` first; a dialog asks by itself.
 */
@Injectable({ providedIn: 'root' })
export class UnsavedChanges {
  private readonly sources = new Set<() => UnsavedText | null>();

  private readonly asked = signal<{ text: UnsavedText; answer: (leave: boolean) => void } | null>(
    null,
  );

  /** What the question "Leave without saving?" shows; null while it isn't asked. */
  readonly question = this.asked.asReadonly();

  constructor() {
    const view = inject(DOCUMENT).defaultView;
    const warn = (event: BeforeUnloadEvent) => {
      if (this.current()) {
        event.preventDefault();
      }
    };

    view?.addEventListener('beforeunload', warn);

    inject(DestroyRef).onDestroy(() => view?.removeEventListener('beforeunload', warn));
  }

  /** `source` returns null while its text is unchanged. Returns how to stop. */
  register(source: () => UnsavedText | null): () => void {
    this.sources.add(source);

    return () => this.sources.delete(source);
  }

  /** True at once when nothing was changed, else the owner's answer. */
  mayLeave(): Promise<boolean> {
    const text = this.current();

    if (!text) {
      return Promise.resolve(true);
    }

    this.asked()?.answer(false);

    return new Promise((resolve) => {
      this.asked.set({
        text,
        answer: (leave) => {
          this.asked.set(null);

          if (leave) {
            text.discard();
          }

          resolve(leave);
        },
      });
    });
  }

  private current(): UnsavedText | null {
    for (const source of this.sources) {
      const text = source();

      if (text) {
        return text;
      }
    }

    return null;
  }
}

/** For the routes of pages that hold such names. */
export const keepUnsaved: CanDeactivateFn<unknown> = () => inject(UnsavedChanges).mayLeave();
