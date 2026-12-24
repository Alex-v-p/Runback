import { Injectable } from '@angular/core';

import { SharedDialog } from '../layers/shared-dialog';
import type { NamedPlaythrough, PlaythroughSave } from './named-playthrough';

export { playthroughNameError } from './playthrough-name';

export interface JoinPlaythroughsRequest {
  gameId: string;
  /** For the words about a name that is taken. */
  gameTitle: string;
  from: { id: string; title: string };
  others: { id: string; title: string }[];
  save: PlaythroughSave;
}

@Injectable({ providedIn: 'root' })
export class JoinPlaythroughs extends SharedDialog<JoinPlaythroughsRequest, NamedPlaythrough> {
  // Slice D1-U fills this: () => import('./join-playthroughs-dialog').then((file) => file.JoinPlaythroughsDialog)
  protected override readonly load = null;
}
