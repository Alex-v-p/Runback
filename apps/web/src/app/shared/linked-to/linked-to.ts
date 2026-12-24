/** What a file or recording is linked to. Slice D3-V6 builds it; until then it draws nothing. */

import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';

import type { SubjectFile } from '../library/subject-file';

export type LinkedAbout =
  { kind: 'file'; file: SubjectFile } | { kind: 'recording'; recordingId: string };

@Component({
  selector: 'app-linked-to',
  template: '',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class LinkedTo {
  readonly about = input.required<LinkedAbout>();

  /**
   * Why "Open and keep watching" is greyed; empty when it works, null when there is no player.
   */
  readonly keepWatching = input<string | null>(null);

  readonly openKept = output<{ entryId: string }>();
}
