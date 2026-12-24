/** The menu of a playthrough (board S02, rule 50). */

import type { MenuItem } from '../layers/menus';
import { NextToPlay, playEntry } from './game-menu';
import { greyed, menuOf } from './menu-parts';

export type PlaythroughEntryId =
  | 'resume'
  | 'playNewest'
  | 'rename'
  | 'note'
  | 'join'
  | 'openInOrganise'
  | 'copyLink'
  | 'history'
  | 'ungroup'
  | 'dontGroup';

export interface PlaythroughMenuFacts {
  next: NextToPlay | null;
  hasNote: boolean;
  /** The game has two playthroughs or more. */
  hasOthers: boolean;
  suggested: boolean;
}

export interface PlaythroughMenuPlace {
  unreachable: boolean;
  onOrganise?: boolean;
}

export function playthroughMenu(
  facts: PlaythroughMenuFacts,
  { unreachable, onOrganise }: PlaythroughMenuPlace,
): MenuItem[] {
  const last = facts.suggested
    ? ({ id: 'dontGroup', label: 'Don’t group' } as const)
    : ({ id: 'ungroup', label: 'Ungroup' } as const);

  return menuOf(
    [
      facts.next && playEntry(facts.next),
      greyed({ id: 'rename', label: 'Rename…', icon: 'edit' }, unreachable),
      !onOrganise &&
        greyed(
          {
            id: 'note',
            label: facts.hasNote ? 'Change the note…' : 'Add a note…',
            icon: 'file',
          },
          unreachable,
        ),
      facts.hasOthers &&
        greyed({ id: 'join', label: 'Join with another playthrough…', icon: 'link' }, unreachable),
      { id: 'openInOrganise', label: 'Open in organise', icon: 'layers' },
      { id: 'copyLink', label: 'Copy link', icon: 'link' },
      { id: 'history', label: 'History', icon: 'history' },
    ],
    [greyed({ ...last, icon: 'x' }, unreachable)],
  );
}
