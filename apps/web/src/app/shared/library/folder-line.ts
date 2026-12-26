import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { Address } from '../../core/addresses/addresses';
import { Icon } from '../ui/icon';

/**
 * The exact place of a file, a link to that folder except while selecting (`link` null). It breaks
 * only after a slash; a single folder name that is longer than the line may still break.
 */
@Component({
  selector: 'app-folder-line',
  imports: [Icon, RouterLink],
  template: `
    <a
      class="inline-flex min-h-8 min-w-0 items-center gap-1.5 text-small text-muted no-underline
        phone:min-h-11"
      [routerLink]="link()?.commands"
      [queryParams]="link()?.queryParams"
    >
      <app-icon class="self-start pt-1.5 phone:pt-3" name="folder" [size]="15" />

      <!-- Each part is a box of its own, and a box takes no underline from around it. -->
      <span class="min-w-0 wrap-break-word">
        @for (part of parts(); track $index; let last = $last) {
          <span class="inline-block max-w-full">
            <span class="underline decoration-edge underline-offset-3">{{ part }}</span>
            {{ last ? '' : '/ ' }}
          </span>
        }
      </span>
    </a>
  `,
  host: { class: 'flex min-w-0' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FolderLine {
  readonly source = input.required<string>();

  /** As stored, with slashes; empty for the top of the source. */
  readonly path = input('');

  readonly link = input.required<Address | null>();

  protected readonly parts = computed(() => [
    this.source(),
    ...this.path().split('/').filter(Boolean),
  ]);
}
