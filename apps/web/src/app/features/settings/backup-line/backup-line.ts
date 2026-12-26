import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  afterRenderEffect,
  inject,
  input,
  output,
  untracked,
} from '@angular/core';

import { Icon } from '../../../shared/ui/icon';

/**
 * The Backup row of Settings. ASSUMPTION(D4-35): until the server tells about backups (B20), only
 * the demo library has something true to say, so a library of own recordings has no row.
 */
@Component({
  selector: 'app-backup-line',
  imports: [Icon],
  template: `
    @if (demo()) {
      <div class="border-b border-line">
        <button
          type="button"
          class="flex min-h-17 w-full cursor-pointer items-center gap-4 rounded-control border-0
            bg-transparent px-0 py-3 text-left text-text"
          [attr.aria-expanded]="open()"
          aria-controls="backup-details"
          (click)="toggled.emit(!open())"
        >
          <app-icon class="text-muted" name="layers" />

          <span class="min-w-0 flex-1">
            <span class="block text-body font-semibold">Backup</span>

            <span class="block text-control text-muted">No backup yet</span>
          </span>

          <app-icon class="text-muted" [name]="open() ? 'up' : 'down'" />
        </button>

        <div id="backup-details" [hidden]="!open()">
          <p class="border-t border-line py-4 pl-9 text-control text-muted">
            These are made-up recordings, so there is nothing to back up. In a library with your own
            recordings, this shows your last backup.
          </p>
        </div>
      </div>
    }
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class BackupLine {
  readonly demo = input.required<boolean>();

  readonly open = input.required<boolean>();

  readonly toggled = output<boolean>();

  constructor() {
    const host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
    let looked = false;

    // Opened by its address: the row is brought into view once it is there.
    afterRenderEffect(() => {
      if (looked || !this.demo()) {
        return;
      }

      looked = true;

      if (untracked(this.open)) {
        host.scrollIntoView?.({ block: 'nearest' });
      }
    });
  }
}
