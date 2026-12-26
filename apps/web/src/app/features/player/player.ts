import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-player-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Player" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Player {}
