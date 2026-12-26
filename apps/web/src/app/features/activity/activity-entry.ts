import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-activity-entry-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Activity entry" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ActivityEntry {}
