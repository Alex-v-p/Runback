import { Injectable } from '@angular/core';

import { SharedDialog } from '../layers/shared-dialog';
import type { NamedPlaythrough, PlaythroughSave } from './named-playthrough';

export { playthroughNameError } from './playthrough-name';

export interface NewPlaythroughRequest {
  gameId: string;
  /** For the words about a name that is taken. */
  gameTitle: string;
  taken: string[];
  count: number;
  save: PlaythroughSave;
}

@Injectable({ providedIn: 'root' })
export class NewPlaythrough extends SharedDialog<NewPlaythroughRequest, NamedPlaythrough> {
  // Slice D1-U fills this: () => import('./new-playthrough-dialog').then((file) => file.NewPlaythroughDialog)
  protected override readonly load = null;
}
