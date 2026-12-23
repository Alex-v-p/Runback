/** The menu of a folder (board S02). */

import { GREYED_REASONS } from '../../core/availability/reasons';
import type { MenuItem } from '../layers/menus';
import { greyed, menuOf } from './menu-parts';

export type FolderEntryId =
  | 'open'
  | 'showInGame'
  | 'fixGame'
  | 'checkNow'
  | 'copyLink'
  | 'copyPath'
  | 'select'
  | 'history'
  | 'leaveOut'
  | 'includeAgain';

export interface FolderMenuFacts {
  leftOut: boolean;
  /** The folder belongs to one game. */
  hasOneGame: boolean;
  hasFilesDirectly: boolean;
  /** Its place can't be reached now. */
  away?: boolean;
  beingChecked?: boolean;
}

export interface FolderMenuPlace {
  unreachable: boolean;
  /** Search has no Select for folders. */
  inSearch?: boolean;
}

export function folderMenu(
  facts: FolderMenuFacts,
  { unreachable, inSearch }: FolderMenuPlace,
): MenuItem[] {
  const copyLink = { id: 'copyLink', label: 'Copy link', icon: 'link' } as const;
  const copyPath = { id: 'copyPath', label: 'Copy path', icon: 'copy' } as const;
  const history = { id: 'history', label: 'History', icon: 'history' } as const;

  // A left out folder has these four and nothing else.
  if (facts.leftOut) {
    return menuOf([
      greyed({ id: 'includeAgain', label: 'Include again', icon: 'refresh' }, unreachable),
      copyLink,
      copyPath,
      history,
    ]);
  }

  return menuOf(
    [
      { id: 'open', label: 'Open', icon: 'folder', key: 'Enter' },
      facts.hasOneGame && { id: 'showInGame', label: 'Show in game', icon: 'games' },
    ],
    [
      greyed(
        { id: 'fixGame', label: 'Fix game for this folder…', icon: 'edit', key: 'G' },
        unreachable,
      ),
      greyed(
        { id: 'checkNow', label: 'Check this folder now', icon: 'refresh' },
        unreachable,
        checkReason(facts),
      ),
      copyLink,
      copyPath,
    ],
    [
      !inSearch && {
        id: 'select',
        label: 'Select',
        icon: 'check',
        key: 'Space',
        reason: facts.hasFilesDirectly ? undefined : GREYED_REASONS.nothingToSelect,
      },
      history,
      greyed({ id: 'leaveOut', label: 'Leave out of Runback…', icon: 'left-out' }, unreachable),
    ],
  );
}

function checkReason({ away, beingChecked }: FolderMenuFacts): string | null {
  if (away) {
    return 'Can’t be reached now';
  }

  return beingChecked ? GREYED_REASONS.alreadyBeingChecked : null;
}
