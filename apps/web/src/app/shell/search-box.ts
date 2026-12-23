import { NgComponentOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, InjectionToken, Type, inject } from '@angular/core';
import { Router } from '@angular/router';

import { addresses } from '../core/addresses/addresses';
import { SearchWords } from '../core/navigation/page-head';
import { Icon } from '../shared/ui/icon';

/**
 * The names under the search box while something is typed (criterion 56): a component with an input
 * `words`. Empty until Quick open provides it.
 */
export const SEARCH_NAMES = new InjectionToken<Type<unknown> | null>('search names', {
  providedIn: 'root',
  factory: () => null,
});

@Component({
  selector: 'app-search-box',
  imports: [Icon, NgComponentOutlet],
  template: `
    <search aria-label="Search">
      <form
        class="flex min-h-11 items-center gap-3 rounded-field border border-edge bg-surface px-4"
        (submit)="submit($event)"
      >
        <app-icon class="text-muted" name="search" [size]="18" />

        <input
          #box
          type="search"
          class="min-w-0 flex-1 border-0 bg-transparent py-2 text-body text-text placeholder:text-subtle"
          data-search-box
          aria-label="Search"
          aria-keyshortcuts="/"
          placeholder="Search recordings, files and notes"
          autocomplete="off"
          [value]="words()"
          (input)="words.set(box.value)"
        />

        <kbd
          class="rounded-length border border-edge px-1.5 text-small text-muted"
          aria-hidden="true"
        >
          Ctrl K
        </kbd>
      </form>

      @if (names) {
        <ng-container *ngComponentOutlet="names; inputs: { words: words() }" />
      }
    </search>
  `,
  host: { class: 'relative block w-search min-w-0 max-w-full' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SearchBox {
  private readonly router = inject(Router);

  protected readonly names = inject(SEARCH_NAMES);

  private readonly searchWords = inject(SearchWords);

  protected readonly words = this.searchWords.words;

  protected submit(event: Event): void {
    event.preventDefault();

    const { commands, queryParams } = addresses.search({
      q: this.words().trim(),
    });

    void this.router.navigate(commands, { queryParams });

    if (!this.searchWords.kept) {
      this.words.set('');
    }
  }
}
