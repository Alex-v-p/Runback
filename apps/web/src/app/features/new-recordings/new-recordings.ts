import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-new-recordings-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="New recordings" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class NewRecordings {}
