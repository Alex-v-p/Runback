/** Activity: what changed, when and who did it, by day. */

import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { addresses } from '../../../core/addresses/addresses';
import { keepFocusIn } from '../../../core/keyboard/focus';
import { RovingList } from '../../../core/keyboard/roving-list';
import { ProblemReport } from '../../../core/messages/report';
import { Button } from '../../../shared/ui/button';
import { Icon } from '../../../shared/ui/icon';
import { Loading } from '../../../shared/ui/loading';
import { PageLine } from '../../../shared/ui/page-line';
import { PageTitle } from '../../../shared/ui/page-title';
import { StatePanel } from '../../../shared/ui/state-panel';
import { ActivityRow } from '../activity-line/activity-row';
import { ActivityStore } from '../activity.store';
import { ActivityEntryPanel } from '../entry/entry-panel';
import { ActivityEnd } from './activity-end';
import { aboutName } from './filters/about-name';
import { ActivityFilters } from './filters/activity-filters';
import type { Thing } from './filters/anything-search';

@Component({
  selector: 'app-activity-page',
  imports: [
    ActivityEnd,
    ActivityEntryPanel,
    ActivityFilters,
    ActivityRow,
    Button,
    Icon,
    Loading,
    PageLine,
    PageTitle,
    RouterLink,
    RovingList,
    StatePanel,
  ],
  providers: [ActivityStore],
  templateUrl: './activity-page.html',
  host: { class: 'flex flex-col gap-5' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ActivityPage {
  protected readonly store = inject(ActivityStore);

  private readonly problems = inject(ProblemReport);

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  protected readonly folders = addresses.folders();

  protected readonly list = this.store.list;

  /** Nothing has happened at all: search and filters are then left out. */
  protected readonly isEmpty = computed(
    () => this.list.first.phase() === 'ready' && this.list.items().length === 0,
  );

  protected readonly nothingYet = computed(() => this.isEmpty() && !this.store.narrowed());

  /** The thing that was picked under Anything, until a line about it says its name. */
  protected readonly picked = signal<Thing | null>(null);

  protected readonly aboutName = computed(() => {
    const { about } = this.store.query();
    const picked = this.picked();

    if (!about) {
      return '';
    }

    return picked?.about === about ? picked.name : aboutName(about, this.list.items());
  });

  protected readonly newWords = computed(() => {
    const count = this.list.newCount();

    if (count > 99) {
      return 'Many new entries.';
    }

    return count === 1 ? '1 new entry.' : `${count} new entries.`;
  });

  protected readonly noFit = computed(() => {
    const words = this.store.words().length > 0;
    const filters = this.store.filters() > 0;
    const q = this.store.query().q;

    if (words && filters) {
      return `No line has “${q}” with these filters. Try another word, or fewer filters.`;
    }

    return words
      ? `No line has “${q}”. Try another word.`
      : 'No line fits these filters. Try fewer filters.';
  });

  protected showNew(): void {
    // The line leaves once its lines are in the list.
    keepFocusIn(this.host);
    this.list.showNew();
    this.host.ownerDocument.defaultView?.scrollTo(0, 0);
  }

  protected showDetails(): void {
    this.problems.show({
      sentence: 'Activity couldn’t be loaded.',
      when: new Date(),
      reference: this.list.first.error()?.correlationId ?? null,
    });
  }
}
