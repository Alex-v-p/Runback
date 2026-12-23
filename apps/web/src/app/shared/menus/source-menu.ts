/** The menu of a source (board S03). */

import { GREYED_REASONS } from '../../core/availability/reasons';
import type { MenuItem } from '../layers/menus';
import { greyed, menuOf } from './menu-parts';

export type SourceEntryId =
  'checkNow' | 'openInFolders' | 'rename' | 'chooseYears' | 'history' | 'stopUsing';

export interface SourceMenuFacts {
  hasYears: boolean;
  beingChecked: boolean;
}

export function sourceMenu(
  { hasYears, beingChecked }: SourceMenuFacts,
  { unreachable }: { unreachable: boolean },
): MenuItem[] {
  return menuOf(
    [
      greyed(
        { id: 'checkNow', label: 'Check now', icon: 'refresh' },
        unreachable,
        beingChecked ? GREYED_REASONS.alreadyBeingChecked : null,
      ),
      { id: 'openInFolders', label: 'Open in Folders', icon: 'folder' },
    ],
    [
      greyed({ id: 'rename', label: 'Rename…', icon: 'edit' }, unreachable),
      hasYears && greyed({ id: 'chooseYears', label: 'Choose years…', icon: 'list' }, unreachable),
      { id: 'history', label: 'History', icon: 'history' },
    ],
    [greyed({ id: 'stopUsing', label: 'Stop using this source…', icon: 'x' }, unreachable)],
  );
}
