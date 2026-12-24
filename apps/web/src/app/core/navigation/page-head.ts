import { Injectable, Signal, computed, effect, inject, signal } from '@angular/core';
import { Title } from '@angular/platform-browser';

export interface PageHeading {
  title: string;
  /** On the phone the title stands in the top bar and not in the page. */
  inBar: boolean;
  /** Said after "Back to results", for example "“red warden” in the whole library". */
  beside?: string;
  /** For the browser tab where it isn't the title, such as "Home". */
  tab?: string;
}

/** The title of the page on screen: for the top bar, the browser tab and the line back. */
@Injectable({ providedIn: 'root' })
export class PageHead {
  private readonly pages = signal<Signal<PageHeading>[]>([]);

  /** A new page registers before the old one is gone, so the last one counts. */
  readonly heading = computed(() => this.pages().at(-1)?.());

  constructor() {
    const documentTitle = inject(Title);

    effect(() => {
      const heading = this.heading();
      const title = heading?.tab ?? heading?.title;

      documentTitle.setTitle(title ? `${title}, Runback` : 'Runback');
    });
  }

  /** Returns how to take the page off. */
  register(heading: Signal<PageHeading>): () => void {
    this.pages.update((all) => [...all, heading]);

    return () => this.pages.update((all) => all.filter((each) => each !== heading));
  }
}

/** The words in the search box. A page that keeps them there, such as Search, reads and sets them. */
@Injectable({ providedIn: 'root' })
export class SearchWords {
  readonly words = signal('');

  private keepers = 0;

  /** Whether the words stay in the box after Enter. */
  get kept(): boolean {
    return this.keepers > 0;
  }

  /** Returns how to let go, which empties the box. */
  keep(): () => void {
    this.keepers += 1;

    return () => {
      this.keepers -= 1;

      if (!this.kept) {
        this.words.set('');
      }
    };
  }
}
