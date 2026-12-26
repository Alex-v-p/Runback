import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-files-that-need-a-look-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Files that need a look" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FilesThatNeedALook {}
