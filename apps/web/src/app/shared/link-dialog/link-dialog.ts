/** Link to a recording. */

import { Injectable } from '@angular/core';

import { SharedDialog } from '../layers/shared-dialog';
import type { SubjectFile } from '../library/subject-file';

export interface LinkRequest {
  about:
    | { kind: 'files'; files: SubjectFile[] } // 1 to 500 of one kind, no videos
    | { kind: 'target'; target: { type: 'recording' | 'playthrough'; id: string; title: string } };
  /** Ticked beforehand, only from the page of the file itself (D3 criterion 46). */
  suggested?: { type: 'recording' | 'playthrough'; id: string };
}

export interface LinkResult {
  eventId: string;
  links: number;
}

@Injectable({ providedIn: 'root' })
export class LinkDialog extends SharedDialog<LinkRequest, LinkResult> {
  // Slice D3-V6 fills this: () => import('./link-form').then((file) => file.LinkForm)
  protected override readonly load = null;
}
