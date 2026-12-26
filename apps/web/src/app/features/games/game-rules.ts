import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-game-rules-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Your game rules" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class GameRules {}
