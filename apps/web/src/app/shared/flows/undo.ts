/** Undo of one change in the library, from the message that says it worked. */

import { Injectable, inject } from '@angular/core';

import { ApiClient } from '../../core/api/api-client';
import { ApiError } from '../../core/api/api-error';
import { createChange } from '../../core/api/change';
import { ERROR_TEXT } from '../../core/format/errors';
import { Messages } from '../../core/messages/messages';

export interface UndoWords {
  /** The whole sentence when the Undo didn't get through. */
  failed: string;
  /** Names the thing when it was changed again, for example "the bookmark at 1:12:36". */
  what: string;
  /** Where a newer bookmark would be in the way, as `placeWords` writes it. */
  place?: string;
}

@Injectable({ providedIn: 'root' })
export class LibraryUndo {
  private readonly api = inject(ApiClient);

  private readonly messages = inject(Messages);

  /** `undone` lets the page look again. */
  run(eventId: string, words: UndoWords, undone?: () => void): void {
    const change = createChange((context) =>
      this.api.post(`/library/undo/${eventId}`, null, context),
    );
    const attempt = () =>
      change.run().subscribe({
        next: () => undone?.(),
        error: (error: unknown) => {
          // A refusal stays one, so it has no Try again.
          if (error instanceof ApiError && error.status === 409) {
            this.refused(error.code, words, undone);

            return;
          }

          this.messages.saveFailed(error, {
            what: 'The undo',
            failed: words.failed,
            detail: 'Runback couldn’t undo this change.',
            retry: attempt,
            subject: `undo ${eventId}`,
          });
        },
      });

    attempt();
  }

  private refused(code: string, { what, place }: UndoWords, undone?: () => void): void {
    if (code === 'already_undone') {
      undone?.();

      return;
    }

    // ASSUMPTION(D67): the API gives no time of the other change, so S-5 without its time.
    // ASSUMPTION(see-history): See history comes with the history page.
    this.messages.failed(
      code === 'already_bookmarked' && place
        ? `This can’t be undone any more, because there is a new bookmark ${place}.`
        : ERROR_TEXT.undoGone(what),
    );
  }
}
