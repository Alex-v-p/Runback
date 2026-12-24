import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import { addresses } from '../../core/addresses/addresses';
import { Button } from '../ui/button';
import { StatePanel } from '../ui/state-panel';

/** An old link, bookmark or history line of a source that is no longer used (board S09). */
@Component({
  selector: 'app-source-stopped',
  imports: [Button, RouterLink, StatePanel],
  template: `
    <app-state-panel
      icon="power"
      heading="You stopped using this source"
      [text]="source() + ' is not part of the library now. Your notes and bookmarks are kept.'"
    >
      <a appButton [routerLink]="sources.commands">Go to Sources</a>
    </app-state-panel>
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SourceStopped {
  readonly source = input.required<string>();

  protected readonly sources = addresses.sources();
}
