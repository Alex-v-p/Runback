import { Injectable, inject, untracked } from '@angular/core';

import { Messages } from '../../core/messages/messages';
import { createOutletStack } from './outlet-stack';

/** Which outlet draws the messages. */
@Injectable({ providedIn: 'root' })
export class MessageOutlets {
  private readonly messages = inject(Messages);

  private readonly outlets = createOutletStack();

  readonly top = this.outlets.top;

  /** Returns how to take it away. */
  add(outlet: object): () => void {
    const remove = this.outlets.add(outlet);

    untracked(() => this.messages.releaseAll());

    return () => {
      remove();
      this.messages.releaseAll();
    };
  }
}
