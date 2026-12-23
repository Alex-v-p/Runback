/** The menu of a note in search results (board S03). */

import type { MenuItem } from '../layers/menus';
import { greyed, menuOf } from './menu-parts';

export type NoteEntryId = 'open' | 'change' | 'copyLink' | 'showInFolder' | 'showInGame' | 'remove';

export interface NoteMenuFacts {
  /** A recording or file has a folder; a playthrough doesn't. */
  about: 'recording' | 'file' | 'playthrough';
  hasGame: boolean;
}

export function noteMenu(
  { about, hasGame }: NoteMenuFacts,
  { unreachable }: { unreachable: boolean },
): MenuItem[] {
  return menuOf(
    [
      { id: 'open', label: 'Open', icon: 'eye', key: 'Enter' },
      greyed({ id: 'change', label: 'Change note…', icon: 'edit', key: 'E' }, unreachable),
      { id: 'copyLink', label: 'Copy link', icon: 'link' },
      about !== 'playthrough' && { id: 'showInFolder', label: 'Show in folder', icon: 'folder' },
      hasGame && { id: 'showInGame', label: 'Show in game', icon: 'games' },
    ],
    [greyed({ id: 'remove', label: 'Remove note', icon: 'trash', key: 'Del' }, unreachable)],
  );
}
