/** The dialog of "It really is empty…", "This is right…" and "They really are gone…". */

import { Injectable } from '@angular/core';

import { SharedDialog } from '../layers/shared-dialog';

export interface YearQuestionRequest {
  sourceId: string;
  sourceKey: string;
  year: string;
  fromCheckUp?: boolean;
}

export interface YearQuestionResult {
  /** `solved`: everything was back. */
  outcome: 'saved' | 'waits' | 'solved';
  eventId: string | null;
}

@Injectable({ providedIn: 'root' })
export class YearQuestion extends SharedDialog<YearQuestionRequest, YearQuestionResult> {
  // Slice D4-T6 fills this: () => import('./year-question-dialog').then((file) => file.YearQuestionDialog)
  protected override readonly load = null;
}
