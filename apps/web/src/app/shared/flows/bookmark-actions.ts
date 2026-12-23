/** Saving a whole file to bookmarks and removing a bookmark, the same from every page (M5). */

import { Injectable, inject } from '@angular/core';

import { ApiClient } from '../../core/api/api-client';
import { createChange } from '../../core/api/change';
import type { components } from '../../core/api/generated/schema';
import { formatPosition } from '../../core/format/durations';
import { Messages } from '../../core/messages/messages';
import { LibraryUndo } from './undo';

type BookmarkChange = components['schemas']['BookmarkChange'];

type BookmarkRemoval = components['schemas']['BookmarkRemoval'];

export interface RemovableBookmark {
  id: string;
  target: 'moment' | 'file' | 'page';
  /** The second as the card shows it. */
  positionMs: number | null;
  /** Of a video: a recording; anything else is a file. */
  ofRecording: boolean;
  fileName: string;
}

@Injectable({ providedIn: 'root' })
export class BookmarkActions {
  private readonly api = inject(ApiClient);

  private readonly messages = inject(Messages);

  private readonly undo = inject(LibraryUndo);

  /** The whole item, without a time. `changed` lets the page look again. */
  saveWhole(entryId: string, fileName: string, changed?: () => void): void {
    const change = createChange((context) =>
      this.api.post<BookmarkChange>('/library/bookmarks', { entry_id: entryId }, context),
    );
    const attempt = () =>
      change.run().subscribe({
        next: ({ event_id }) => {
          changed?.();
          this.messages.worked('Saved to bookmarks', {
            undo: event_id ? () => this.undo.run(event_id, 'The bookmark', changed) : undefined,
          });
        },
        error: (error: unknown) =>
          this.messages.saveFailed(error, {
            what: 'The bookmark',
            failed: `${fileName} wasn’t bookmarked.`,
            detail: 'Runback couldn’t save this bookmark.',
            retry: attempt,
          }),
      });

    attempt();
  }

  /** At once, without a question. */
  remove(bookmark: RemovableBookmark, removed?: () => void): void {
    const change = createChange((context) =>
      this.api.delete<BookmarkRemoval>(`/library/bookmarks/${bookmark.id}`, context),
    );
    const attempt = () =>
      change.run().subscribe({
        next: ({ event_id }) => {
          removed?.();
          this.messages.worked(removedText(bookmark), {
            undo: () => this.undo.run(event_id, 'The bookmark', removed),
          });
        },
        error: (error: unknown) =>
          this.messages.saveFailed(error, {
            what: 'The bookmark',
            failed: notRemovedText(bookmark),
            detail: 'Runback couldn’t remove this bookmark.',
            retry: attempt,
          }),
      });

    attempt();
  }
}

function removedText({ target, ofRecording }: RemovableBookmark): string {
  const untouched = ofRecording && target !== 'page' ? 'recording' : 'file';

  return `Bookmark removed. The ${untouched} is untouched.`;
}

function notRemovedText({ target, positionMs, fileName }: RemovableBookmark): string {
  return target === 'moment' && positionMs !== null
    ? `The bookmark at ${formatPosition(positionMs)} wasn’t removed.`
    : `The bookmark on ${fileName} wasn’t removed.`;
}
