/** What the menus of every kind share: how an entry is greyed, and how a choice is handled. */

import { UNREACHABLE_REASON } from '../../core/availability/reasons';
import type { MenuEntry, MenuItem } from '../layers/menus';

/** A `null` or `false` in a list of entries is one that never fits here, so it is left out. */
export type EntryOrGap = MenuEntry | null | false;

/** One function per entry. A page leaves out what it can't do yet; the entry is then absent. */
export type MenuHandlers<Id extends string> = Partial<Record<Id, () => void>>;

/** Puts a line between the groups that have entries. */
export function menuOf(...groups: EntryOrGap[][]): MenuItem[] {
  const filled = groups
    .map((group) => group.filter((entry): entry is MenuEntry => !!entry))
    .filter((group) => group.length > 0);

  return filled.flatMap((group, index) => (index === 0 ? group : ['divider' as const, ...group]));
}

/**
 * Greys an entry. While Runback can't be reached that reason goes before every other (rule 44);
 * it is only for entries that change something, check, try or fetch the original.
 */
export function greyed(
  entry: MenuEntry,
  unreachable: boolean,
  reason: string | null = null,
): MenuEntry {
  if (unreachable) {
    return { ...entry, reason: UNREACHABLE_REASON };
  }

  return reason ? { ...entry, reason } : entry;
}

/**
 * The entries that someone can act on. One that is greyed on purpose (`blocked`) stays: it needs
 * nobody behind it. A passing reason doesn't keep an entry that the page can't do.
 */
export function offered<Id extends string>(
  items: MenuItem[],
  handlers: MenuHandlers<Id>,
): MenuItem[] {
  const groups: EntryOrGap[][] = [[]];

  for (const item of items) {
    if (item === 'divider') {
      groups.push([]);
    } else if (item.blocked || item.id in handlers) {
      groups.at(-1)!.push(item);
    }
  }

  return menuOf(...groups);
}

export function chooseEntry<Id extends string>(chosen: string, handlers: MenuHandlers<Id>): void {
  handlers[chosen as Id]?.();
}
