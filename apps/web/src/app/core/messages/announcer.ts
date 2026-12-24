import { Injectable, signal } from '@angular/core';

/** Words for a screen reader, which one of the message outlets takes and puts on the page. */
class Announcements {
  private readonly words = signal('');

  private taken = '';

  add(words: string): void {
    // The same words twice are read twice only when the text differs.
    this.words.update((before) => (before === words ? `${words} ` : words));
  }

  /** What is new since the last time, or null. */
  take(): string | null {
    const words = this.words();

    if (words === this.taken) {
      return null;
    }

    this.taken = words;

    return words;
  }
}

/**
 * What a screen reader hears (rule 168): failures at once, the rest when it is silent. The message
 * outlets hold the two regions, which must be on the page before their words change.
 */
@Injectable({ providedIn: 'root' })
export class Announcer {
  readonly polite = new Announcements();

  readonly urgent = new Announcements();

  say(words: string): void {
    this.polite.add(words);
  }

  alert(words: string): void {
    this.urgent.add(words);
  }
}
