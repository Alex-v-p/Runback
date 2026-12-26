import { Location } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, inject, input, output } from '@angular/core';
import { Router } from '@angular/router';

import { addresses } from '../core/addresses/addresses';
import { formatCount } from '../core/format/numbers';
import { MenuFacts } from '../core/navigation/menu-facts';
import { PageHead } from '../core/navigation/page-head';
import { QuickOpen } from '../core/navigation/quick-open';
import { WayBack } from '../core/navigation/way-back';
import { SignOut } from '../core/session/sign-out';
import { MenuItem, Menus } from '../shared/layers/menus';
import { Icon } from '../shared/ui/icon';
import { Logo } from './logo';
import { UPKEEP_LINKS } from './menu-entries';

/** The bar on top of the phone. */
@Component({
  selector: 'app-top-bar',
  imports: [Icon, Logo],
  templateUrl: './top-bar.html',
  host: { class: 'sticky top-0 z-20 block bg-bg' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class TopBar {
  /** The name of Runback with search and menu, or an arrow back. */
  readonly brand = input.required<boolean>();

  /** Something else stands in place of the page: its title isn't said, and Back leads to it. */
  readonly covered = input(false);

  readonly pageAsked = output<void>();

  private readonly facts = inject(MenuFacts);

  private readonly pageHead = inject(PageHead);

  private readonly quickOpen = inject(QuickOpen);

  private readonly menus = inject(Menus);

  private readonly signOut = inject(SignOut);

  private readonly router = inject(Router);

  private readonly location = inject(Location);

  private readonly wayBack = inject(WayBack);

  protected readonly title = computed(() => {
    const heading = this.pageHead.heading();

    return heading?.inBar && !this.covered() ? heading.title : '';
  });

  protected readonly toDecide = this.facts.toDecide;

  /** The number is left out while it isn't known, as when it is 0. */
  protected readonly menuName = computed(() => this.withToDecide('Menu'));

  protected menuOpen(button: HTMLElement): boolean {
    return this.menus.current()?.anchor === button;
  }

  protected search(): void {
    this.quickOpen.open();
  }

  protected back(): void {
    if (this.covered()) {
      this.pageAsked.emit();

      return;
    }

    // A page opened from a link has nothing before it.
    if (this.wayBack.hasEarlier()) {
      this.location.back();
    } else {
      void this.router.navigate(addresses.home().commands);
    }
  }

  protected async openMenu(anchor: HTMLElement): Promise<void> {
    const links: MenuItem[] = UPKEEP_LINKS.map(({ name, icon }) => ({
      id: name,
      icon,
      label: name === 'Check-up' ? this.withToDecide(name) : name,
    }));
    const chosen = await this.menus.open({
      title: 'Menu',
      anchor,
      items: [...links, 'divider', { id: 'sign-out', label: 'Sign out', icon: 'power' }],
    });
    const link = UPKEEP_LINKS.find(({ name }) => name === chosen);

    if (link) {
      void this.router.navigate(link.address.commands, {
        state: { mainMenu: true },
      });
    } else if (chosen === 'sign-out') {
      this.signOut.run();
    }
  }

  private withToDecide(name: string): string {
    const count = this.toDecide();

    return count ? `${name}, ${formatCount(count)} to decide` : name;
  }
}
