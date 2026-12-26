import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { Address } from '../../core/addresses/addresses';
import { formatDay } from '../../core/format/dates';
import { formatFolderLine } from '../../core/format/names';
import { Button } from '../ui/button';
import { StatePanel } from '../ui/state-panel';

export interface LastPlace {
  source: string;
  path: string;
  link: Address;
}

/**
 * The box on the page of a file that is no longer in its folder (board S09). It only comes without
 * the same file elsewhere and without a copy with checked timing; those play at once. The saved
 * picture, details, note and bookmarks stay below it.
 */
@Component({
  selector: 'app-missing-file',
  imports: [Button, RouterLink, StatePanel],
  template: `
    <app-state-panel
      icon="missing"
      tone="warn"
      heading="This file is no longer in its folder"
      [text]="text()"
    >
      @if (copyHeight(); as height) {
        <button appButton="primary" type="button" (click)="playCopy.emit()">
          Play the smaller copy, {{ height }}p
        </button>
      }

      <a appButton [routerLink]="place().link.commands" [queryParams]="place().link.queryParams">
        Show in folder
      </a>

      <!-- ASSUMPTION(BE5b): greyed until hiding has a safe Undo. -->
      <button appButton="quiet" type="button" [off]="true">Hide</button>
    </app-state-panel>
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class MissingFile {
  readonly place = input.required<LastPlace>();

  // ASSUMPTION(BE2): the API may not say since when; the sentence is then left out.
  readonly missingSince = input<string | null>(null);

  /** Of a copy whose timing isn't checked; it plays from its own place. */
  readonly copyHeight = input<number | null>(null);

  readonly playCopy = output<void>();

  protected readonly text = computed(() => {
    const { source, path } = this.place();
    const since = this.missingSince();
    const missing = since
      ? `Missing since ${formatDay(since, new Date())}, after a complete check. `
      : '';

    return `${missing}Last known place: ${formatFolderLine(source, path)}.`;
  });
}
