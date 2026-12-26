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
        class="@container flex min-h-11 items-center gap-3 rounded-field border border-edge bg-surface px-4"
        data-search-form
        (click)="box.focus()"
        (submit)="submit($event)"
      >
        <app-icon class="text-muted" name="search" [size]="18" />

        <!-- The words are drawn here and not as a placeholder, so that large text can wrap. -->
        <span class="grid min-w-0 flex-1">
          @if (!words()) {
            <span
              class="pointer-events-none col-start-1 row-start-1 self-center py-2 text-body text-subtle"
              aria-hidden="true"
            >
              {{ hint }}
            </span>
          }

          <input
            #box
            type="search"
            class="col-start-1 row-start-1 w-full min-w-0 border-0 bg-transparent py-2 text-body text-text"
            data-search-box
            aria-label="Search"
            aria-keyshortcuts="/"
            autocomplete="off"
            [attr.aria-placeholder]="hint"
            [value]="words()"
            (input)="words.set(box.value)"
          />
        </span>

        <kbd
          class="rounded-length border border-edge px-1.5 text-small text-muted @max-[24rem]:hidden"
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

  protected readonly hint = 'Search recordings, files and notes';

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
