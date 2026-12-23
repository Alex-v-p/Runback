/** What the bar offers for the ticked items, and what it says about them (board S04). */

import { UNREACHABLE_REASON } from '../../core/availability/reasons';
import { ERROR_TEXT } from '../../core/format/errors';
import { formatCount, formatCounted } from '../../core/format/numbers';
import type { IconName } from '../ui/icon-paths';
import type { MediaKind } from '../library/still';
import type { SelectableItem } from './selection';

export type SelectionActionId =
  | 'saveToBookmarks'
  | 'removeFromBookmarks'
  | 'fixGame'
  | 'addToPlaythrough'
  | 'linkToRecording'
  | 'hide'
  | 'showAgain';

export interface SelectionAction {
  id: SelectionActionId;
  label: string;
  /** Under its sign on the phone. */
  short: string;
  icon: IconName;
  reason?: string;
  blocked?: boolean;
}

export interface SelectionContext {
  unreachable: boolean;
  tooMany?: boolean;
  insideFolder?: boolean;
  /** New recordings: how many have no suggestion to accept. */
  withoutSuggestion?: number;
}

/** An action is there only when it fits every ticked item. */
export function selectionActions(
  items: SelectableItem[],
  { unreachable }: SelectionContext,
): SelectionAction[] {
  if (items.length === 0) {
    return [];
  }

  const kinds = new Set(items.map((item) => item.kind));
  const onlyRecordings = kinds.size === 1 && kinds.has('video');
  const allBookmarked = items.every((item) => item.bookmarked);
  const allHidden = items.every((item) => item.hidden);

  const actions: (SelectionAction | false)[] = [
    allBookmarked
      ? {
          id: 'removeFromBookmarks',
          label: 'Remove from bookmarks',
          short: 'Remove from bookmarks',
          icon: 'bookmark',
        }
      : { id: 'saveToBookmarks', label: 'Save to bookmarks', short: 'Bookmark', icon: 'bookmark' },
    { id: 'fixGame', label: 'Fix game…', short: 'Fix game', icon: 'edit' },
    onlyRecordings &&
      oneGame(items) && {
        id: 'addToPlaythrough',
        label: 'Add to playthrough…',
        short: 'Playthrough',
        icon: 'layers',
      },
    kinds.size === 1 &&
      !kinds.has('video') && {
        id: 'linkToRecording',
        label: 'Link to a recording…',
        short: 'Link to a recording',
        icon: 'video',
      },
    // ASSUMPTION(BE5b): hiding has no safe Undo yet, so it is greyed.
    allHidden
      ? {
          id: 'showAgain',
          label: 'Show in library again',
          short: 'Show in library again',
          icon: 'eye',
          blocked: true,
        }
      : { id: 'hide', label: 'Hide', short: 'Hide', icon: 'eye-off', blocked: true },
  ];

  return actions
    .filter((action): action is SelectionAction => !!action)
    .map((action) => (unreachable ? { ...action, reason: UNREACHABLE_REASON } : action));
}

/** At most two lines: the first two that fit (rule 194). */
export function selectionLines(
  items: SelectableItem[],
  { unreachable, tooMany, insideFolder, withoutSuggestion = 0 }: SelectionContext,
): string[] {
  const away = items.filter((item) => item.away).length;
  const kinds = new Set(items.map((item) => item.kind));
  const onlyRecordings = kinds.size === 1 && kinds.has('video');

  const lines = [
    unreachable && UNREACHABLE_REASON,
    tooMany && ERROR_TEXT.tooMany(!!insideFolder),
    away > 0 &&
      `${away} of them can’t be reached now. All these actions still work, because they only ` +
        'change Runback.',
    withoutSuggestion > 0 &&
      `${withoutSuggestion} of them ${withoutSuggestion === 1 ? 'has' : 'have'} no suggestion. ` +
        'Use Fix game.',
    onlyRecordings && !oneGame(items) && 'Add to playthrough needs recordings of one game.',
    kinds.size > 1 && 'Add to playthrough and Link to a recording need items of one kind.',
  ];

  return lines.filter((line): line is string => !!line).slice(0, 2);
}

const KIND_WORDS: Readonly<Record<MediaKind, [string, string]>> = {
  video: ['video', 'videos'],
  image: ['image', 'images'],
  pdf: ['PDF', 'PDFs'],
  other: ['other file', 'other files'],
};

/** "3 selected", or by kind when there are several: "2 videos and 1 PDF". */
export function selectionCount(items: SelectableItem[]): string {
  const counts = (Object.keys(KIND_WORDS) as MediaKind[])
    .map((kind) => [kind, items.filter((item) => item.kind === kind).length] as const)
    .filter(([, count]) => count > 0);

  if (counts.length < 2) {
    return `${formatCount(items.length)} selected`;
  }

  const words = counts.map(([kind, count]) => formatCounted(count, ...KIND_WORDS[kind]));

  return `${words.slice(0, -1).join(', ')} and ${words.at(-1)}`;
}

function oneGame(items: SelectableItem[]): boolean {
  const games = new Set(items.map((item) => item.gameId ?? null));

  return games.size === 1 && !games.has(null);
}
