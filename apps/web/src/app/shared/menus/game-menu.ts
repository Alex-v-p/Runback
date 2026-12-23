/** The menu of a game (board S02). */

import { GREYED_REASONS, PlayContext, playBlockedReason } from '../../core/availability/reasons';
import type { StateKey } from '../../core/availability/states';
import { formatPosition } from '../../core/format/durations';
import { formatCount } from '../../core/format/numbers';
import type { MenuEntry, MenuItem } from '../layers/menus';
import { greyed, menuOf } from './menu-parts';

export type GameEntryId =
  | 'resume'
  | 'playNewest'
  | 'showFolders'
  | 'search'
  | 'rename'
  | 'changeCover'
  | 'join'
  | 'organise'
  | 'copyLink'
  | 'history';

/** The recording that Resume or Play the newest would open. */
export interface NextToPlay {
  name: string;
  /** Null when none was started and not finished: then the newest is played. */
  resumeAtMs: number | null;
  states: StateKey[];
  play?: PlayContext;
}

export interface GameMenuFacts {
  /** Null for a game without recordings. */
  next: NextToPlay | null;
  folders: number;
  hasPictures: boolean;
}

export function gameMenu(
  facts: GameMenuFacts,
  { unreachable }: { unreachable: boolean },
): MenuItem[] {
  const folders =
    facts.folders === 1 ? 'Show its folder' : `Show its ${formatCount(facts.folders)} folders`;

  return menuOf(
    [
      facts.next && playEntry(facts.next),
      { id: 'showFolders', label: folders, icon: 'folder' },
      { id: 'search', label: 'Search in this game', icon: 'search' },
    ],
    [
      greyed({ id: 'rename', label: 'Rename…', icon: 'edit' }, unreachable),
      greyed(
        { id: 'changeCover', label: 'Change cover…', icon: 'image' },
        unreachable,
        facts.hasPictures ? null : GREYED_REASONS.noPictures,
      ),
      greyed({ id: 'join', label: 'Join with another game…', icon: 'link' }, unreachable),
      !!facts.next && { id: 'organise', label: 'Organise playthroughs', icon: 'layers' },
    ],
    [
      { id: 'copyLink', label: 'Copy link', icon: 'link' },
      { id: 'history', label: 'History', icon: 'history' },
    ],
  );
}

/** Also the first entry of a playthrough. It has no key: Enter opens the card. */
export function playEntry({ name, resumeAtMs, states, play }: NextToPlay): MenuEntry {
  const reason = playBlockedReason(states, play) ?? undefined;

  return resumeAtMs
    ? {
        id: 'resume',
        label: `Resume ${name} at ${formatPosition(resumeAtMs)}`,
        icon: 'play',
        reason,
      }
    : { id: 'playNewest', label: 'Play the newest', icon: 'play', reason };
}
