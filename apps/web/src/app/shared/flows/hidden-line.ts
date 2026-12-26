import { ChangeDetectionStrategy, Component } from '@angular/core';

import { Button } from '../ui/button';
import { PageLine } from '../ui/page-line';

/** On the page of a hidden file, opened from an old link or a bookmark (board S09). */
@Component({
  selector: 'app-hidden-line',
  imports: [Button, PageLine],
  template: `
    <app-page-line
      tone="accent"
      heading="Hidden by you"
      text="It plays as usual. It isn’t in Home, Games or Search."
    >
      <!-- ASSUMPTION(BE5b): greyed until hiding has a safe Undo. -->
      <button appButton type="button" size="small" [off]="true">Show in library again</button>
    </app-page-line>
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class HiddenLine {}
