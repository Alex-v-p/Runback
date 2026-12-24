import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-settings-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Settings" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Settings {}
