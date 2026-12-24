import { ChangeDetectionStrategy, Component, DestroyRef, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';

import { addresses } from '../../core/addresses/addresses';
import { ERROR_TEXT } from '../../core/format/errors';
import { PageHead } from '../../core/navigation/page-head';
import { Button } from '../../shared/ui/button';
import { StatePanel } from '../../shared/ui/state-panel';

/** S-6, inside the normal frame so the menu keeps working. */
@Component({
  selector: 'app-not-found',
  imports: [Button, RouterLink, StatePanel],
  template: `
    <app-state-panel asTitle icon="search" heading="Nothing here" [text]="text">
      <a appButton="primary" [routerLink]="home">Go to Home</a>

      <a appButton [routerLink]="search">Search</a>
    </app-state-panel>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class NotFound {
  protected readonly text = ERROR_TEXT.nothingHere;

  protected readonly home = addresses.home().commands;

  protected readonly search = addresses.search().commands;

  constructor() {
    const heading = signal({ title: 'Nothing here', inBar: false });

    // ASSUMPTION(BE4a): an old address of a renamed folder or a joined game also ends here.
    inject(DestroyRef).onDestroy(inject(PageHead).register(heading));
  }
}
