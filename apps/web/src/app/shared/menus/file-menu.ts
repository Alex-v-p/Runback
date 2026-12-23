/** The menu of a recording, picture, PDF or other file (board S01, rules 41 to 48). */

import {
  GREYED_REASONS,
  PlayContext,
  downloadBlockedReason,
  openOriginalBlockedReason,
  playBlockedReason,
} from '../../core/availability/reasons';
import type { StateKey } from '../../core/availability/states';
import { formatPosition } from '../../core/format/durations';
import { formatSize } from '../../core/format/numbers';
import type { MenuItem } from '../layers/menus';
import type { MediaKind } from '../library/still';
import { EntryOrGap, greyed, menuOf } from './menu-parts';

export type FileEntryId =
  | 'resume'
  | 'playFromStart'
  | 'open'
  | 'saveToBookmarks'
  | 'removeFromBookmarks'
  | 'showInFolder'
  | 'showInGame'
  | 'fixGame'
  | 'addToPlaythrough'
  | 'linkToRecording'
  | 'copyLink'
  | 'copyPath'
  | 'download'
  | 'openOriginal'
  | 'select'
  | 'details'
  | 'history'
  | 'hide'
  | 'showAgain';

export interface FileMenuFacts {
  kind: MediaKind;
  states: StateKey[];
  /** 0 bytes has nothing to download; null when the size isn't known. */
  sizeBytes: number | null;
  hasGame: boolean;
  /** Where the recording was left; null when it wasn't started or was finished. */
  resumeAtMs?: number | null;
  // ASSUMPTION(BE10b): no list says yet that a file is bookmarked, so pages leave this out.
  bookmarked?: boolean;
  /** What else decides whether it plays, such as a copy elsewhere (rule 41). */
  play?: PlayContext;
}

export interface FileMenuPlace {
  unreachable: boolean;
  /** A list, where the item can be ticked and has a Details panel. */
  inList?: boolean;
  /** Organise, where the tick boxes always show. */
  onOrganise?: boolean;
  onOwnFolderPage?: boolean;
  onOwnGamePage?: boolean;
  /** The page of a picture, PDF or other file, which has two entries more. */
  inViewer?: boolean;
}

export function fileMenu(facts: FileMenuFacts, place: FileMenuPlace): MenuItem[] {
  return menuOf(
    playEntries(facts, place),
    [
      bookmarkEntry(facts, place),
      !place.onOwnFolderPage && { id: 'showInFolder', label: 'Show in folder', icon: 'folder' },
      facts.hasGame &&
        !place.onOwnGamePage && { id: 'showInGame', label: 'Show in game', icon: 'games' },
    ],
    changeEntries(facts, place),
    [
      !!place.inList &&
        !place.onOrganise && { id: 'select', label: 'Select', icon: 'check', key: 'Space' },
      !!place.inList && { id: 'details', label: 'Details', icon: 'info', key: 'I' },
      { id: 'history', label: 'History', icon: 'history' },
      hideEntry(facts, place),
    ],
  );
}

function playEntries(facts: FileMenuFacts, place: FileMenuPlace): EntryOrGap[] {
  // Open is never greyed: its page says what is wrong (rule 43).
  if (facts.kind !== 'video') {
    return [{ id: 'open', label: 'Open', icon: 'eye', key: 'Enter' }];
  }

  // Playing changes nothing, so it also works while Runback can't be reached.
  const reason = playBlockedReason(facts.states, facts.play) ?? undefined;
  const resume = !!facts.resumeAtMs;

  return [
    resume && {
      id: 'resume',
      label: `Resume at ${formatPosition(facts.resumeAtMs!)}`,
      icon: 'play',
      key: 'Enter',
      reason,
    },
    {
      id: 'playFromStart',
      label: 'Play from the start',
      icon: 'undo',
      key: resume ? undefined : 'Enter',
      reason,
    },
  ];
}

function changeEntries(facts: FileMenuFacts, place: FileMenuPlace): EntryOrGap[] {
  const { unreachable } = place;
  const context: PlayContext = { ...facts.play, runbackUnreachable: unreachable };

  return [
    greyed({ id: 'fixGame', label: 'Fix game…', icon: 'edit', key: 'G' }, unreachable),
    facts.kind === 'video'
      ? greyed(
          { id: 'addToPlaythrough', label: 'Add to playthrough…', icon: 'layers' },
          unreachable,
          playthroughReason(facts),
        )
      : greyed(
          { id: 'linkToRecording', label: 'Link to a recording…', icon: 'video' },
          unreachable,
        ),
    { id: 'copyLink', label: 'Copy link', icon: 'link' },
    !!place.inViewer && { id: 'copyPath', label: 'Copy path', icon: 'copy' },
    facts.sizeBytes !== 0 && {
      id: 'download',
      label: downloadLabel(facts.sizeBytes),
      icon: 'download',
      reason: downloadBlockedReason(facts.states, context) ?? undefined,
    },
    !!place.inViewer && {
      id: 'openOriginal',
      label: 'Open the original',
      icon: 'file',
      reason: openOriginalBlockedReason(facts.states, context) ?? undefined,
    },
  ];
}

function bookmarkEntry(facts: FileMenuFacts, { unreachable }: FileMenuPlace): EntryOrGap {
  const entry = facts.bookmarked
    ? ({ id: 'removeFromBookmarks', label: 'Remove from bookmarks' } as const)
    : ({ id: 'saveToBookmarks', label: 'Save to bookmarks' } as const);

  return greyed({ ...entry, icon: 'bookmark', key: 'B' }, unreachable);
}

// ASSUMPTION(BE5b): hiding has no safe Undo yet, so both entries are greyed. The boards give no
// words for that.
function hideEntry(facts: FileMenuFacts, { unreachable }: FileMenuPlace): EntryOrGap {
  const entry = facts.states.includes('hidden')
    ? ({ id: 'showAgain', label: 'Show in library again', icon: 'eye' } as const)
    : ({ id: 'hide', label: 'Hide from library', icon: 'eye-off' } as const);

  return greyed({ ...entry, blocked: true }, unreachable);
}

function playthroughReason({ hasGame, states }: FileMenuFacts): string | null {
  if (!hasGame) {
    return GREYED_REASONS.chooseGameFirst;
  }

  return states.includes('stillRecording') ? GREYED_REASONS.stillRecording : null;
}

function downloadLabel(sizeBytes: number | null): string {
  const label = 'Download the original';

  return sizeBytes === null ? label : `${label}, ${formatSize(sizeBytes)}`;
}
