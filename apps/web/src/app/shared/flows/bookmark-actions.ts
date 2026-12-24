/** Saving a whole file to bookmarks and removing a bookmark, the same from every page (M5). */

import { Injectable, inject, signal } from '@angular/core';

import { ApiClient } from '../../core/api/api-client';
import { ApiError } from '../../core/api/api-error';
import { createChange } from '../../core/api/change';
import { SAVED_CODE } from '../../core/api/request-number';
import type { components } from '../../core/api/generated/schema';
import { Messages } from '../../core/messages/messages';
import { placeWords } from './place-words';
import { LibraryUndo } from './undo';

type BookmarkChange = components['schemas']['BookmarkChange'];

type BookmarkRemoval = components['schemas']['BookmarkRemoval'];

export interface RemovableBookmark {
  id: string;
  target: 'moment' | 'file' | 'page';
  /** The second as the card shows it. */
  positionMs: number | null;
  page?: number | null;
  /** Of a video: a recording; anything else is a file. */
  ofRecording: boolean;
  fileName: string;
}

export interface RemovalChanges {
  /** It is gone: take it off the page. */
  removed?: () => void;
  /** Undo brought it back. */
  restored?: () => void;
}

@Injectable({ providedIn: 'root' })
export class BookmarkActions {
  private readonly api = inject(ApiClient);

  private readonly messages = inject(Messages);

  private readonly undo = inject(LibraryUndo);

  private readonly removing = signal<ReadonlySet<string>>(new Set());

  /** The files whose bookmark is on its way. */
  private readonly saving = new Set<string>();

  /** While its removal is on its way. */
  isRemoving(id: string): boolean {
    return this.removing().has(id);
  }

  /** The whole item, without a time. `changed` lets the page look again. */
  saveWhole(entryId: string, fileName: string, changed?: () => void): void {
    const change = createChange((context) =>
      this.api.post<BookmarkChange>('/library/bookmarks', { entry_id: entryId }, context),
    );
    const attempt = () => {
      // A second press while the first runs is the same one.
      if (this.saving.has(entryId)) {
        return;
      }

      this.saving.add(entryId);

      change.run().subscribe({
        next: ({ event_id }) => {
          this.saving.delete(entryId);
          changed?.();
          this.messages.worked('Saved to bookmarks', {
            undo: event_id
              ? () =>
                  this.undo.run(
                    event_id,
                    {
                      failed: `The bookmark on ${fileName} wasn’t removed.`,
                      what: `the bookmark on ${fileName}`,
                    },
                    changed,
                  )
              : undefined,
          });
        },
        error: (error: unknown) => {
          this.saving.delete(entryId);

          if (error instanceof ApiError && error.code === SAVED_CODE) {
            changed?.();
          }

          this.messages.saveFailed(error, {
            what: 'The bookmark',
            failed: `${fileName} wasn’t bookmarked.`,
            detail: 'Runback couldn’t save this bookmark.',
            retry: attempt,
            subject: `bookmark ${entryId}`,
          });
        },
      });
    };

    attempt();
  }

  /** At once, without a question. A press while it is on its way does nothing. */
  remove(bookmark: RemovableBookmark, { removed, restored }: RemovalChanges = {}): void {
    const { id } = bookmark;
    const place = placeWords(bookmark);
    const change = createChange((context) =>
      this.api.delete<BookmarkRemoval>(`/library/bookmarks/${id}`, context),
    );
    const done = (eventId: string | null) => {
      const words = {
        failed: `The bookmark ${place} wasn’t brought back.`,
        what: `the bookmark ${place}`,
        place,
      };

      removed?.();
      this.messages.worked(removedText(bookmark), {
        undo: eventId ? () => this.undo.run(eventId, words, restored) : undefined,
      });
    };
    const attempt = () => {
      if (this.isRemoving(id)) {
        return;
      }

      this.markRemoving(id, true);

      change.run().subscribe({
        next: ({ event_id }) => {
          this.markRemoving(id, false);
          done(event_id);
        },
        error: (error: unknown) => {
          this.markRemoving(id, false);

          // Gone already, which is what was asked; there is no change of ours to undo.
          if (error instanceof ApiError && (error.status === 404 || error.code === SAVED_CODE)) {
            done(null);

            return;
          }

          this.messages.saveFailed(error, {
            what: 'The bookmark',
            failed: `The bookmark ${place} wasn’t removed.`,
            detail: 'Runback couldn’t remove this bookmark.',
            retry: attempt,
            subject: `remove bookmark ${id}`,
          });
        },
      });
    };

    attempt();
  }

  private markRemoving(id: string, on: boolean): void {
    this.removing.update((ids) => {
      const next = new Set(ids);

      if (on) {
        next.add(id);
      } else {
        next.delete(id);
      }

      return next;
    });
  }
}

function removedText({ target, ofRecording }: RemovableBookmark): string {
  const untouched = ofRecording && target !== 'page' ? 'recording' : 'file';

  return `Bookmark removed. The ${untouched} is untouched.`;
}
