import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-saved-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Saved" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Saved {}
