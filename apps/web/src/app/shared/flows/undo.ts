/** Undo of one change in the library, from the message that says it worked. */

import { Injectable, inject } from '@angular/core';

import { ApiClient } from '../../core/api/api-client';
import { createChange } from '../../core/api/change';
import { Messages } from '../../core/messages/messages';

@Injectable({ providedIn: 'root' })
export class LibraryUndo {
  private readonly api = inject(ApiClient);

  private readonly messages = inject(Messages);

  /** `what` starts "… wasn’t saved." when it fails; `undone` lets the page look again. */
  run(eventId: string, what: string, undone?: () => void): void {
    const change = createChange((context) =>
      this.api.post(`/library/undo/${eventId}`, null, context),
    );
    const attempt = () =>
      change.run().subscribe({
        next: () => undone?.(),
        error: (error: unknown) =>
          this.messages.saveFailed(error, {
            what,
            detail: 'Runback couldn’t undo this change.',
            retry: attempt,
          }),
      });

    attempt();
  }
}
