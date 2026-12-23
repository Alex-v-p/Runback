import { ChangeDetectionStrategy, Component } from '@angular/core';
import { RouterLink, RouterLinkActive } from '@angular/router';

import { Icon } from '../shared/ui/icon';
import { LIBRARY_LINKS } from './menu-entries';

/** The main menu of the phone. */
@Component({
  selector: 'app-tabs',
  imports: [Icon, RouterLink, RouterLinkActive],
  template: `
    <nav aria-label="Main menu">
      <ul class="flex">
        @for (link of links; track link.name) {
          <li class="min-w-0 flex-1">
            <a
              class="flex min-h-14 flex-col items-center justify-center gap-1 border-t-2 border-transparent py-1 text-center text-tab text-muted no-underline wrap-anywhere aria-[current=page]:border-accent aria-[current=page]:font-semibold aria-[current=page]:text-text"
              [routerLink]="link.address.commands"
              [state]="mark"
              routerLinkActive
              ariaCurrentWhenActive="page"
              [routerLinkActiveOptions]="{
                paths: link.exact ? 'exact' : 'subset',
                queryParams: 'ignored',
                fragment: 'ignored',
                matrixParams: 'ignored',
              }"
            >
              <app-icon [name]="link.icon" />

              <span>{{ link.name }}</span>
            </a>
          </li>
        }
      </ul>
    </nav>
  `,
  host: {
    class: 'fixed inset-x-0 bottom-0 z-20 block border-t border-line bg-side',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Tabs {
  protected readonly links = LIBRARY_LINKS;

  protected readonly mark = { mainMenu: true };
}
