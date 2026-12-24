/** Show its folders of a game. It only leads to folders, so it always answers null. */

import { Injectable } from '@angular/core';

import { SharedDialog } from '../layers/shared-dialog';

export interface ShowFoldersRequest {
  game: { id: string; title: string };
}

@Injectable({ providedIn: 'root' })
export class ShowFolders extends SharedDialog<ShowFoldersRequest, never> {
  // Slice D1-F fills this: () => import('./show-folders-dialog').then((file) => file.ShowFoldersDialog)
  protected override readonly load = null;
}
