import { ChangeDetectionStrategy, Component, inject, input } from '@angular/core';
import { RouterLink, RouterLinkActive } from '@angular/router';

import { addresses } from '../core/addresses/addresses';
import { formatCount } from '../core/format/numbers';
import { MenuFacts } from '../core/navigation/menu-facts';
import { MenuFor } from '../shared/layers/menu-for';
import { Icon } from '../shared/ui/icon';
import { TONE_TEXT } from '../shared/ui/state-look';
import { Logo } from './logo';
import { LIBRARY_LINKS, UPKEEP_LINKS } from './menu-entries';
import { SOURCE_MENU } from './source-menu';

/** The menu at the left: 232 px with the sources, or 88 px with signs and their names. */
@Component({
  selector: 'app-side-menu',
  imports: [Icon, Logo, MenuFor, RouterLink, RouterLinkActive],
  templateUrl: './side-menu.html',
  host: {
    class: 'sticky top-0 flex h-dvh shrink-0 flex-col overflow-y-auto scroll-py-2 bg-side',
    '[class]': 'narrow() ? "w-rail" : "w-menu"',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SideMenu {
  readonly narrow = input(false);

  private readonly facts = inject(MenuFacts);

  protected readonly sourceMenu = inject(SOURCE_MENU);

  protected readonly sources = this.facts.sources;

  protected readonly toDecide = this.facts.toDecide;

  protected readonly formatCount = formatCount;

  protected readonly groups = [LIBRARY_LINKS, UPKEEP_LINKS];

  protected readonly addresses = addresses;

  protected readonly toneText = TONE_TEXT;

  protected readonly mark = { mainMenu: true };
}
