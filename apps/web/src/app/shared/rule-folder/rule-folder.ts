/** "Use it for another folder…": saves a rule on the folder that is chosen. */

import { Injectable } from '@angular/core';

import { SharedDialog } from '../layers/shared-dialog';

export interface RuleFolderRequest {
  rule: { id: string; label: string; game: { id: string; title: string } | null };
  fromCheckUp?: boolean;
}

export interface RuleFolderResult {
  eventId: string;
  folder: { sourceKey: string; path: string };
}

@Injectable({ providedIn: 'root' })
export class RuleFolder extends SharedDialog<RuleFolderRequest, RuleFolderResult> {
  // Slice D1-O fills this: () => import('./rule-folder-dialog').then((file) => file.RuleFolderDialog)
  protected override readonly load = null;
}
