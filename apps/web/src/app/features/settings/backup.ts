import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-backup-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Backup" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Backup {}
