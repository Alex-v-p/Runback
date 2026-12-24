import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-folders-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Folders" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Folders {}
