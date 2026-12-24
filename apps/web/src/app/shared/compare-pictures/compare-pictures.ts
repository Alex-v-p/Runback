import { Injectable } from '@angular/core';

import { SharedDialog } from '../layers/shared-dialog';

export interface ComparePicturesRequest {
  first: { contentId: string; name: string; folder: string };
  second: { contentId: string; name: string; folder: string };
  /** What the start differs now; null while it isn't known. */
  shiftMs: number | null;
  /** `look`: only looking, as before an answer. `setShift`: the owner can set the difference. */
  purpose: 'look' | 'setShift';
}

/** At most 10 minutes to either side. Looking answers null. */
export interface ComparePicturesResult {
  eventId: string;
  shiftMs: number;
}

@Injectable({ providedIn: 'root' })
export class ComparePictures extends SharedDialog<ComparePicturesRequest, ComparePicturesResult> {
  // Slice CP fills this: () => import('./compare-pictures-dialog').then((file) => file.ComparePicturesDialog)
  protected override readonly load = null;
}
