import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-game-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Game" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Game {}
