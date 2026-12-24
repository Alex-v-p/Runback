/**
 * Remove a preview or a prepared sound track, with its question (D2 96, 97). There is no Undo, and
 * before slice D2-P9 Remove is absent everywhere: no other code deletes a preview.
 */

import { Injectable } from '@angular/core';

import { SharedDialog } from '../layers/shared-dialog';

export interface RemovePreviewRequest {
  asset: { id: string; kind: 'preview' | 'soundTrack'; name: string };
  recording: { id: string; name: string };
}

export interface RemovePreviewResult {
  removed: true;
}

/** ASSUMPTION(D2-96): the client doesn't name the outcomes yet; slice D2-P9 puts its type here. */
export type RemoveOutcome = unknown;

/** The line under an entry; empty while nothing can be removed. */
export function removeWords(_outcome: RemoveOutcome): string {
  return '';
}

@Injectable({ providedIn: 'root' })
export class RemovePreview extends SharedDialog<RemovePreviewRequest, RemovePreviewResult> {
  // Slice D2-P9 fills this: () => import('./remove-preview-dialog').then((file) => file.RemovePreviewDialog)
  protected override readonly load = null;
}
