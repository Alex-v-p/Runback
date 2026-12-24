import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-games-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Games" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Games {}
