import { ChangeDetectionStrategy, Component, inject, output } from '@angular/core';

import { WindowSize } from '../../core/navigation/window-size';
import { Button } from './button';
import { Icon } from './icon';

/**
 * "Undo…" on a line of Activity or a history (rule 56): always there while the line can be undone.
 * The line puts it at its right end, on the phone under itself. It opens the entry.
 */
@Component({
  selector: 'app-undo-button',
  imports: [Button, Icon],
  template: `
    <button
      [appButton]="windowSize.phone() ? 'quiet' : 'secondary'"
      type="button"
      size="small"
      (click)="opened.emit()"
    >
      <app-icon name="undo" [size]="18" />
      Undo…
    </button>
  `,
  host: { class: 'inline-flex shrink-0' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class UndoButton {
  readonly opened = output<void>();

  protected readonly windowSize = inject(WindowSize);
}
