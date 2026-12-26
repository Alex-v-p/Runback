import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-sources-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Sources" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Sources {}
