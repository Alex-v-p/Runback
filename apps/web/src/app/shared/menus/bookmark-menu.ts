/** The menu of a bookmark (board S03, V15). */

import { PlayContext, playBlockedReason } from '../../core/availability/reasons';
import type { StateKey } from '../../core/availability/states';
import { formatPosition } from '../../core/format/durations';
import type { MenuEntry, MenuItem } from '../layers/menus';
import { greyed, menuOf } from './menu-parts';

export type BookmarkEntryId =
  'play' | 'open' | 'change' | 'copyLink' | 'showInFolder' | 'showInGame' | 'select' | 'remove';

export interface BookmarkMenuFacts {
  target: 'moment' | 'file' | 'page';
  /** The second as the card shows it. */
  positionMs: number | null;
  states: StateKey[];
  hasGame: boolean;
  play?: PlayContext;
}

export interface BookmarkMenuPlace {
  unreachable: boolean;
  inSaved?: boolean;
}

export function bookmarkMenu(
  facts: BookmarkMenuFacts,
  { unreachable, inSaved }: BookmarkMenuPlace,
): MenuItem[] {
  return menuOf(
    [
      firstEntry(facts),
      greyed({ id: 'change', label: 'Name or change…', icon: 'edit', key: 'E' }, unreachable),
      { id: 'copyLink', label: copyLinkLabel(facts.target), icon: 'link' },
      { id: 'showInFolder', label: 'Show in folder', icon: 'folder' },
      facts.hasGame && { id: 'showInGame', label: 'Show in game', icon: 'games' },
    ],
    [
      !!inSaved && { id: 'select', label: 'Select', icon: 'check', key: 'Space' },
      greyed({ id: 'remove', label: 'Remove bookmark', icon: 'trash', key: 'Del' }, unreachable),
    ],
  );
}

function firstEntry({ target, positionMs, states, play }: BookmarkMenuFacts): MenuEntry {
  if (target !== 'moment' || positionMs === null) {
    return { id: 'open', label: 'Open', icon: 'eye', key: 'Enter' };
  }

  return {
    id: 'play',
    label: `Play from ${formatPosition(positionMs)}`,
    icon: 'play',
    key: 'Enter',
    reason: playBlockedReason(states, play) ?? undefined,
  };
}

function copyLinkLabel(target: BookmarkMenuFacts['target']): string {
  switch (target) {
    case 'moment':
      return 'Copy link to this second';
    case 'page':
      return 'Copy link to this page';
    case 'file':
      return 'Copy link';
  }
}
