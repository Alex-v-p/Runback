import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-file-view-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="File" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FileView {}
