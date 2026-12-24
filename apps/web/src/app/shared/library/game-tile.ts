import { ChangeDetectionStrategy, Component, input, output, viewChild } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { Address } from '../../core/addresses/addresses';
import { MenuFor } from '../layers/menu-for';
import type { MenuItem } from '../layers/menus';
import { Icon } from '../ui/icon';
import { Still } from './still';

/** A game: its picture, its name and one line, such as "6 years, 2020 – 2025". */
@Component({
  selector: 'app-game-tile',
  imports: [Icon, MenuFor, RouterLink, Still],
  template: `
    <article
      class="group relative"
      [appMenuFor]="menu()"
      [menuTitle]="title()"
      (menuChosen)="menuChosen.emit($event)"
    >
      <a
        class="flex flex-col gap-2.5 rounded-control text-text no-underline"
        data-roving
        [routerLink]="link().commands"
        [queryParams]="link().queryParams"
      >
        <app-still [src]="src()" />

        <span class="flex flex-col gap-0.5" [class.pr-9]="menu().length > 0">
          <span class="text-body font-semibold wrap-anywhere">{{ title() }}</span>

          <span class="text-small text-muted">{{ line() }}</span>
        </span>
      </a>

      @if (menu().length > 0) {
        <button
          #dots
          type="button"
          class="absolute bottom-1 right-0 inline-flex size-8 cursor-pointer items-center justify-center
            rounded-control border-0 bg-transparent text-text desktop:opacity-0
            desktop:focus-visible:opacity-100 desktop:group-focus-within:opacity-100
            desktop:group-hover:opacity-100 phone:size-11"
          [attr.aria-label]="'More for ' + title()"
          aria-haspopup="menu"
          (click)="openMenu(dots)"
        >
          <app-icon name="more" />
        </button>
      }
    </article>
  `,
  host: { class: 'block min-w-0', '[attr.data-roving-item]': 'itemId()' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class GameTile {
  /** Tells Back which card to return to, also when two have the same link. */
  readonly itemId = input.required<string>();

  readonly title = input.required<string>();

  readonly line = input('');

  readonly src = input('');

  readonly link = input.required<Address>();

  readonly menu = input<MenuItem[]>([]);

  readonly menuChosen = output<string>();

  private readonly menuFor = viewChild.required(MenuFor);

  protected openMenu(anchor: HTMLElement): void {
    this.menuFor().open(anchor);
  }
}
