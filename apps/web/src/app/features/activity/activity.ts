import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-activity-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Activity" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Activity {}
