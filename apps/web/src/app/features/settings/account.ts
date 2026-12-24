import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-account-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Account" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Account {}
