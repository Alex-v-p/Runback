/** What the bookmark form is about, and its words (criterion 60, board S10). */

import type { components } from '../../core/api/generated/schema';
import { formatPosition } from '../../core/format/durations';
import { formatGameAndName } from '../../core/format/names';
import type { MediaKind } from '../library/still';

export type LibraryBookmark = components['schemas']['LibraryBookmark'];

export interface BookmarkSubject {
  /** Null for one that Save makes. */
  id: string | null;
  target: 'moment' | 'file' | 'page';
  /** The second on the clock the form shows. */
  positionMs?: number | null;
  page?: number | null;
  title?: string | null;
  note?: string | null;
  kind: MediaKind;
  fileName: string;
  game?: string | null;
  /** What a new one is made on: the version of a video, else the file. */
  contentId?: string | null;
  entryId?: string | null;
  stillSrc?: string;
}

export function formHeading({ target, positionMs, page, kind }: BookmarkSubject): string {
  if (target === 'moment') {
    return `Bookmark at ${formatPosition(positionMs ?? 0)}`;
  }

  if (target === 'page') {
    return `Bookmark on page ${page}`;
  }

  if (kind === 'video') {
    return 'Bookmark on the whole recording';
  }

  return kind === 'image' ? 'Bookmark on this picture' : 'Bookmark on the whole file';
}

/** "Terraria, Session 10.mp4" under the picture. */
export function formFileLine({ game, fileName }: BookmarkSubject): string {
  return formatGameAndName(game ?? null, fileName);
}

/** Text goes as the owner typed it; only an empty field is no text. */
export function newBookmarkBody(subject: BookmarkSubject, title: string, note: string) {
  return {
    content_id: subject.contentId ?? null,
    entry_id: subject.contentId ? null : (subject.entryId ?? null),
    position_ms: subject.target === 'moment' ? (subject.positionMs ?? null) : null,
    page_number: subject.target === 'page' ? (subject.page ?? null) : null,
    title: title || null,
    note: note || null,
  };
}
