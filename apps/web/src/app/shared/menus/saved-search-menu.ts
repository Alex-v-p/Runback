/** The menu of a saved search (board S03). */

import type { MenuItem } from '../layers/menus';
import { greyed, menuOf } from './menu-parts';

export type SavedSearchEntryId = 'open' | 'rename' | 'change' | 'copyLink' | 'remove';

export interface SavedSearchMenuPlace {
  unreachable: boolean;
  onOwnPage?: boolean;
}

export function savedSearchMenu({ unreachable, onOwnPage }: SavedSearchMenuPlace): MenuItem[] {
  return menuOf(
    [
      !onOwnPage && { id: 'open', label: 'Open', icon: 'search', key: 'Enter' },
      greyed({ id: 'rename', label: 'Rename…', icon: 'edit' }, unreachable),
      !onOwnPage && { id: 'change', label: 'Change this search', icon: 'filter' },
      { id: 'copyLink', label: 'Copy link', icon: 'link' },
    ],
    [
      greyed(
        { id: 'remove', label: 'Delete saved search', icon: 'trash', key: 'Del' },
        unreachable,
      ),
    ],
  );
}
