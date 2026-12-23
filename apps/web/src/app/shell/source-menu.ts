import { InjectionToken } from '@angular/core';

import type { MenuSource } from '../core/navigation/menu-facts';
import type { MenuItem } from '../shared/layers/menus';

export interface SourceMenu {
  items(source: MenuSource): MenuItem[];
  chosen(source: MenuSource, entryId: string): void;
}

/** The menu of a source (S03), on right-click in the menu. Empty until the menus provide it. */
export const SOURCE_MENU = new InjectionToken<SourceMenu | null>('source menu', {
  providedIn: 'root',
  factory: () => null,
});
