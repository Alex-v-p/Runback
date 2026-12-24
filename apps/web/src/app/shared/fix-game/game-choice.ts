/** The list and field to choose a game. Slice D1-C builds it; until then it draws nothing. */

import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';

export interface ChosenGame {
  /** Null for a new game of this name. */
  id: string | null;
  title: string;
}

@Component({
  selector: 'app-game-choice',
  template: '',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class GameChoice {
  readonly suggested = input<{ id: string; title: string }>();

  readonly chosen = output<ChosenGame>();
}
