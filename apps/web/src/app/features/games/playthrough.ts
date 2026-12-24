import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-playthrough-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Playthrough" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Playthrough {}
