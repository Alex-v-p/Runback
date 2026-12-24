/**
 * "Saved. Runback finishes this when the check is done." with Undo, and the other endings. Slice
 * D4-T6 builds it; until then it draws nothing.
 */

import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';

export interface WaitingAnswer {
  kind: 'year' | 'move';
  eventId: string;
  state: 'waits' | 'solved' | 'renewed';
  files: number;
  changed: number;
  name: string | null;
  sourceKey: string;
  year: string | null;
}

@Component({
  selector: 'app-waiting-answer',
  template: '',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class WaitingAnswerPart {
  readonly answer = input.required<WaitingAnswer>();

  readonly layout = input.required<'card' | 'row'>();

  /** The caller shows the question again and puts the focus on its first answer. */
  readonly undone = output<void>();

  readonly showAsked = output<void>();
}
