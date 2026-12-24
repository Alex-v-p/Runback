import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, inject, signal } from '@angular/core';
import { CanDeactivateFn } from '@angular/router';

export interface UnsavedText {
  /** For example "The name “First coal train” is not saved." */
  line: string;
  /** Puts the old text back. */
  discard: () => void;
  /** The text is kept on this device, so a reload or closing the browser doesn't lose it. */
  keptOnDevice?: boolean;
}

/** Returns null while its text is unchanged. */
export type UnsavedSource = () => UnsavedText | null;

interface Question {
  line: string;
  answer: (leave: boolean) => void;
}

const SEVERAL = 'Your changes are not saved.';

/**
 * Names of one line that were changed on a card, a row or in Rename (rule 54). Whatever leads away
 * asks `mayLeave` first; a dialog asks by itself.
 */
@Injectable({ providedIn: 'root' })
export class UnsavedChanges {
  private readonly sources = new Set<UnsavedSource>();

  private readonly asked = signal<Question | null>(null);

  /** What the question "Leave without saving?" shows; null while it isn't asked. */
  readonly question = this.asked.asReadonly();

  constructor() {
    const view = inject(DOCUMENT).defaultView;
    const warn = (event: BeforeUnloadEvent) => {
      if (this.changed().some((text) => !text.keptOnDevice)) {
        event.preventDefault();
      }
    };

    view?.addEventListener('beforeunload', warn);

    inject(DestroyRef).onDestroy(() => view?.removeEventListener('beforeunload', warn));
  }

  /** Returns how to stop. */
  register(source: UnsavedSource): () => void {
    this.sources.add(source);

    return () => this.sources.delete(source);
  }

  /**
   * True at once when nothing was changed, else the owner's answer. Without `only` it is about every
   * text on the page; a part that closes by itself gives its own source.
   */
  mayLeave(only?: UnsavedSource): Promise<boolean> {
    const texts = this.changed(only);

    if (texts.length === 0) {
      return Promise.resolve(true);
    }

    this.asked()?.answer(false);

    return new Promise((resolve) => {
      this.asked.set({
        line: texts.length === 1 ? texts[0].line : SEVERAL,
        answer: (leave) => {
          this.asked.set(null);

          if (leave) {
            texts.forEach((text) => text.discard());
          }

          resolve(leave);
        },
      });
    });
  }

  private changed(only?: UnsavedSource): UnsavedText[] {
    const sources = only ? [only] : [...this.sources];

    return sources.map((source) => source()).filter((text) => text !== null);
  }
}

/** For the routes of pages that hold such names. */
export const keepUnsaved: CanDeactivateFn<unknown> = () => inject(UnsavedChanges).mayLeave();
