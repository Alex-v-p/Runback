/**
 * The block of a waiting year: the numbers, their lists, Check again and the greyed answer. Slice
 * D4-T6 builds it; until then it draws nothing.
 */

import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';

import type { YearQuestionResult } from './year-question';

/** ASSUMPTION(BE4b): the client doesn't name these facts yet; slice D4-T6 puts its type here. */
export type YearQuestionFacts = unknown;

@Component({
  selector: 'app-year-question',
  template: '',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class YearQuestionBlock {
  readonly question = input.required<YearQuestionFacts>();

  readonly place = input.required<'sources' | 'checkUp'>();

  readonly answered = output<YearQuestionResult>();
}
