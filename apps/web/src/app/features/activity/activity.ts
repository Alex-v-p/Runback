/** `/activity` and `/activity/<entry>`. On the phone an entry is a page of its own (D4 76). */

import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute } from '@angular/router';
import { map } from 'rxjs';

import { WindowSize } from '../../core/navigation/window-size';
import { ActivityEntry } from './activity-entry';
import { ActivityPage } from './activity-page/activity-page';

@Component({
  selector: 'app-activity',
  imports: [ActivityEntry, ActivityPage],
  template: `
    @if (isEntryPage()) {
      <app-activity-entry-page />
    } @else {
      <app-activity-page />
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Activity {
  private readonly route = inject(ActivatedRoute);

  private readonly phone = inject(WindowSize).phone;

  private readonly entryId = toSignal(
    this.route.paramMap.pipe(map((params) => params.get('entryId'))),
    { initialValue: this.route.snapshot.paramMap.get('entryId') },
  );

  protected readonly isEntryPage = computed(() => this.phone() && this.entryId() !== null);
}
