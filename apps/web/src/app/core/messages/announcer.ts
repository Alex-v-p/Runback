import { Injectable, signal } from '@angular/core';

/**
 * What a screen reader hears (rule 168): failures at once, the rest when it is silent. The message
 * outlet holds the two regions, which must be on the page before their words change.
 */
@Injectable({ providedIn: 'root' })
export class Announcer {
  private readonly politeWords = signal('');

  private readonly urgentWords = signal('');

  readonly polite = this.politeWords.asReadonly();

  readonly urgent = this.urgentWords.asReadonly();

  say(words: string): void {
    this.politeWords.set(this.asNew(this.politeWords(), words));
  }

  alert(words: string): void {
    this.urgentWords.set(this.asNew(this.urgentWords(), words));
  }

  // The same words twice are read twice only when the text differs.
  private asNew(shown: string, words: string): string {
    return shown === words ? `${words} ` : words;
  }
}
