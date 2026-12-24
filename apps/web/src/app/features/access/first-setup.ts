import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-first-setup-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="First setup" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FirstSetup {}
