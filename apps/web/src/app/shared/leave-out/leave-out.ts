/** Leave out, and Include again, of a folder or year. */

import { Injectable } from '@angular/core';

import { SharedDialog } from '../layers/shared-dialog';

export interface LeaveOutRequest {
  place: { sourceId: string; sourceKey: string; path: string; name: string; isYear: boolean };
}

export interface LeaveOutResult {
  eventId: string;
  filesLeft: number;
}

@Injectable({ providedIn: 'root' })
export class LeaveOut extends SharedDialog<LeaveOutRequest, LeaveOutResult> {
  // Slice D1-J fills this: () => import('./leave-out-dialog').then((file) => file.LeaveOutDialog)
  protected override readonly load = null;

  /** Include again has no dialog. Becomes true together with `isBuilt`. */
  readonly canInclude: boolean = false;

  /** Saves at once, with Undo in the message. */
  includeAgain(_place: LeaveOutRequest['place'], _changed?: () => void): void {
    // Nothing until slice D1-J; `canInclude` keeps its button away.
  }

  /** For the busy button of Include again. */
  isWorking(_place: LeaveOutRequest['place']): boolean {
    return false;
  }
}
