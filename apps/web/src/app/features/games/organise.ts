import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-organise-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Organise playthroughs" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Organise {}
