import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-folder-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Folder" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Folder {}
