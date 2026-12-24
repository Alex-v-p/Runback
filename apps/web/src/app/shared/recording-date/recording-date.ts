import { Injectable } from '@angular/core';

import type { RecordedDate } from '../../core/format/dates';
import { SharedDialog } from '../layers/shared-dialog';
import type { SubjectFile } from '../library/subject-file';

export interface RecordingDateRequest {
  recordings: SubjectFile[]; // 1 to 500, all with recordingId
  fromCheckUp?: boolean;
}

export interface RecordingDateResult {
  eventId: string;
  outcome: 'date' | 'unknown' | 'automatic';
  /** Of one recording; null for several. */
  recorded: RecordedDate | null;
  confirmed: boolean;
}

@Injectable({ providedIn: 'root' })
export class RecordingDateDialog extends SharedDialog<RecordingDateRequest, RecordingDateResult> {
  // Slice D1-H fills this: () => import('./recording-date-form').then((file) => file.RecordingDateForm)
  protected override readonly load = null;
}
