import { ChangeDetectionStrategy, Component, input } from '@angular/core';

import { PageTitle } from './page-title';

/** A page whose address exists already and whose content comes later. */
@Component({
  selector: 'app-unbuilt-page',
  imports: [PageTitle],
  template: `
    <app-page-title [text]="heading()" />

    <p class="mt-2 text-muted">This page isn’t built yet.</p>
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class UnbuiltPage {
  readonly heading = input.required<string>();
}
