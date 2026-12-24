import { ChangeDetectionStrategy, Component } from '@angular/core';

import { ActivityPage } from './activity-page/activity-page';

@Component({
  selector: 'app-activity',
  imports: [ActivityPage],
  template: '<app-activity-page />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Activity {}
