import { ChangeDetectionStrategy, Component, inject } from '@angular/core';

import { Shortcuts } from '../../core/keyboard/shortcuts';
import { HistoryPanel } from '../history-panel/history-panel';
import { QuickOpenLayer } from '../quick-open/quick-open-layer';
import { CopyDialog } from './copy-dialog';
import { KeyList } from './key-list';
import { LeaveDialog } from './leave-dialog';
import { MenuOutlet } from './menu-outlet';
import { MessageOutlet } from './message-outlet';
import { ReportDialog } from './report-dialog';
import { SharedDialogOutlet } from './shared-dialog-outlet';

/** Everything that lies over any page. The frame holds it once. */
@Component({
  selector: 'app-overlays',
  imports: [
    CopyDialog,
    HistoryPanel,
    KeyList,
    LeaveDialog,
    MenuOutlet,
    MessageOutlet,
    QuickOpenLayer,
    ReportDialog,
    SharedDialogOutlet,
  ],
  template: `
    <app-menu-outlet />

    @if (shortcuts.listOpen()) {
      <app-key-list />
    }

    <app-shared-dialog-outlet />

    <!-- Deferred, so that neither adds to the first bundle. -->
    @defer (on immediate) {
      <app-history-panel />
    }

    @defer (on idle) {
      <app-quick-open />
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
