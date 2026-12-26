import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-home-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Home" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Home {}
