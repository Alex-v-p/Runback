import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-no-game-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="No game yet" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class NoGame {}
