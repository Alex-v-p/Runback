/** Previews made by Runback. It never opens the player, and always answers null. */

import { Injectable } from '@angular/core';

import { SharedDialog } from '../layers/shared-dialog';

export interface PreviewsRequest {
  /** Only for the ring on the lines of this recording. */
  recordingId?: string;
}

@Injectable({ providedIn: 'root' })
export class PreviewsDialog extends SharedDialog<PreviewsRequest, never> {
  // Slice D2-P9 fills this: () => import('./previews-list').then((file) => file.PreviewsList)
  protected override readonly load = null;
}
