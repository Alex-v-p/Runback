import { ChangeDetectionStrategy, Component, inject } from '@angular/core';

import { Shortcuts } from '../../core/keyboard/shortcuts';
import { CopyDialog } from './copy-dialog';
import { KeyList } from './key-list';
import { LeaveDialog } from './leave-dialog';
import { MenuOutlet } from './menu-outlet';
import { MessageOutlet } from './message-outlet';
import { ReportDialog } from './report-dialog';

/** Everything that lies over any page. The frame holds it once. */
@Component({
  selector: 'app-overlays',
  imports: [CopyDialog, KeyList, LeaveDialog, MenuOutlet, MessageOutlet, ReportDialog],
  template: `
    <app-menu-outlet />

    @if (shortcuts.listOpen()) {
      <app-key-list />
    }

    <app-leave-dialog />
    <app-report-dialog />
    <app-copy-dialog />
    <app-message-outlet />
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Overlays {
  protected readonly shortcuts = inject(Shortcuts);
}
