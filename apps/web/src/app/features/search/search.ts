import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-search-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Search" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Search {}
