/** The game of a recording or file, and why. Slice D2-P6 builds it; until then it draws nothing. */

import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';

import type { SubjectFile } from '../library/subject-file';

@Component({
  selector: 'app-game-line',
  template: '',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class GameLine {
  readonly file = input.required<SubjectFile>();

  readonly place = input.required<'player' | 'viewer'>();

  readonly changed = output<void>();
}
