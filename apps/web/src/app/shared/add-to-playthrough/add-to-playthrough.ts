import { Injectable } from '@angular/core';

import { SharedDialog } from '../layers/shared-dialog';
import type { SubjectFile } from '../library/subject-file';

export interface AddToPlaythroughRequest {
  gameId: string;
  recordings: SubjectFile[]; // one game, 1 to 500
}

export interface AddToPlaythroughResult {
  eventId: string;
  playthrough: { id: string; title: string };
  made: boolean;
  moved: number;
}

@Injectable({ providedIn: 'root' })
export class AddToPlaythrough extends SharedDialog<
  AddToPlaythroughRequest,
  AddToPlaythroughResult
> {
  // Slice D1-U fills this: () => import('./add-to-playthrough-dialog').then((file) => file.AddToPlaythroughDialog)
  protected override readonly load = null;
}
