import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-check-up-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Check-up" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class CheckUp {}
