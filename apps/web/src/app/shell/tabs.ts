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
      <!-- The room around the tabs holds their ring. With large text the row scrolls. -->
      <!-- The room at the sides gives way first, so that four tabs fit with large text. -->
      <ul class="flex overflow-x-auto px-[min(--spacing(1.5),1.5vw)] pb-3 pt-1.5" tabindex="-1">
        @for (link of links; track link.name) {
          <li class="flex-1">
            <a
              #tab
              class="group scroll-mx-1.5 flex min-h-14 flex-col items-center justify-center gap-0.75 whitespace-nowrap rounded-control border-t-2 border-transparent px-[min(--spacing(1),1vw)] py-1 text-center text-tab text-muted no-underline aria-[current=page]:border-accent aria-[current=page]:font-heading aria-[current=page]:text-text forced-colors:border-[Canvas] forced-colors:aria-[current=page]:border-[Highlight]"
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
              (focus)="showWhole(tab)"
              (isActiveChange)="$event && showWhole(tab)"
            >
              <app-icon
                class="group-aria-[current=page]:text-accent"
                [name]="link.icon"
                [size]="22"
              />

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

  /** With its ring: the browser leaves a tab that is half on screen where it is. */
  protected showWhole(tab: HTMLElement): void {
    tab.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
  }
}
