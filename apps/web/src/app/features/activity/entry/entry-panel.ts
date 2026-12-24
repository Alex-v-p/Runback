/** The opened entry beside the list. Slice D4-T10 builds it; until then it draws nothing. */

import { ChangeDetectionStrategy, Component, InjectionToken, input, output } from '@angular/core';

/**
 * False until slice D4-T10. The list then offers no "Undo…", which only an opened entry can carry
 * out. T10 makes this true.
 */
export const ENTRY_PANEL_IS_BUILT = new InjectionToken<boolean>('ENTRY_PANEL_IS_BUILT', {
  providedIn: 'root',
  factory: () => false,
});

@Component({
  selector: 'app-activity-entry-panel',
  template: '',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ActivityEntryPanel {
  readonly entryId = input.required<string>();

  readonly closed = output<void>();
}
