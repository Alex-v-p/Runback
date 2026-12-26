/** Activity: what changed, when and who did it, by day. */

import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  effect,
  inject,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { addresses } from '../../../core/addresses/addresses';
import { formatCounted } from '../../../core/format/numbers';
import { focusPageTitle } from '../../../core/keyboard/focus';
import { RovingList } from '../../../core/keyboard/roving-list';
import { ProblemReport } from '../../../core/messages/report';
import { formatReference } from '../../../core/messages/save-failure';
import { LongListEnd } from '../../../shared/long-list/long-list-end';
import { Button } from '../../../shared/ui/button';
import { Icon } from '../../../shared/ui/icon';
import { Loading } from '../../../shared/ui/loading';
import { PageLine } from '../../../shared/ui/page-line';
import { NewItemsLine } from '../../../shared/ui/new-items-line';
import { PageTitle } from '../../../shared/ui/page-title';
import { PartFailedLine } from '../../../shared/ui/part-failed-line';
import { StatePanel } from '../../../shared/ui/state-panel';
import { ActivityRow } from '../activity-line/activity-row';
import { ActivityStore } from '../activity.store';
import { searchedWords } from './activity-query';
import { ActivityEntryPanel, ENTRY_PANEL_IS_BUILT } from '../entry/entry-panel';
import { aboutName } from './filters/about-name';
import { ActivityFilters } from './filters/activity-filters';
import type { Thing } from './filters/anything-search';

@Component({
  selector: 'app-activity-page',
  imports: [
    ActivityEntryPanel,
    ActivityFilters,
    ActivityRow,
    Button,
    Icon,
    Loading,
    LongListEnd,
    NewItemsLine,
    PageLine,
    PageTitle,
    PartFailedLine,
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

  private readonly injector = inject(Injector);

  protected readonly entryIsBuilt = inject(ENTRY_PANEL_IS_BUILT);

  protected readonly folders = addresses.folders();

  protected readonly list = this.store.list;

  /** Nothing has happened at all: search and filters are then left out. */
  protected readonly isEmpty = computed(
    () => this.list.first.phase() === 'ready' && this.store.lines().length === 0,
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

    return picked?.about === about ? picked.name : aboutName(about, this.store.lines());
  });

  protected readonly endWords = computed(() => {
    const narrowed = this.store.narrowed();
    // Without a filter everything is loaded at the end, so the lines can be counted.
    const all = narrowed ? this.store.total() : this.list.items().length;

    // From the day of an entry the newer ones aren't counted.
    if (all === null || this.list.newCount() > 0 || this.store.startsInThePast()) {
      return 'That’s all.';
    }

    const counted = formatCounted(all, 'entry', 'entries');

    if (narrowed && all === 1) {
      return 'That’s all, 1 entry that fits.';
    }

    return narrowed ? `That’s all ${counted} that fit.` : `That’s all ${counted}.`;
  });

  /** Whether words narrow the list. */
  protected readonly searched = computed(() => searchedWords(this.store.query()) !== '');

  protected readonly noFit = computed(() => {
    // Not the words to highlight: a search for signs alone has none, and still narrows the list.
    const words = this.searched();
    const filters = this.store.filters() > 0;
    const q = this.store.query().q;

    if (words && filters) {
      return `No line has “${q}” with these filters. Try another word, or fewer filters.`;
    }

    return words
      ? `No line has “${q}”. Try another word.`
      : 'No line fits these filters. Try fewer filters.';
  });

  /** The pressed button leaves with the empty panel, so the focus goes to the title. */
  protected clearWords(): void {
    this.store.change({ q: undefined });
    focusPageTitle(this.host.ownerDocument);
  }

  protected clearFilters(): void {
    this.store.clearFilters();
    focusPageTitle(this.host.ownerDocument);
  }

  protected showNew(): void {
    this.list.showNew();
    this.host.ownerDocument.defaultView?.scrollTo(0, 0);
  }

  /** The newer lines arrive above, and what is being read stays where it is. */
  protected showNewer(): void {
    const first = this.host.querySelector<HTMLElement>('li[data-roving-item]');
    const before = first?.getBoundingClientRect().top ?? 0;

    this.store.loadNewer();

    const arrived = effect(
      () => {
        if (this.store.loadingNewer()) {
          return;
        }

        arrived.destroy();
        afterNextRender(
          () => {
            const { ownerDocument } = this.host;

            if (!first?.isConnected) {
              return;
            }

            ownerDocument.defaultView?.scrollBy?.(0, first.getBoundingClientRect().top - before);

            // At the newest line the button leaves; the focus goes to the line it stood above.
            if (ownerDocument.activeElement === ownerDocument.body) {
              first.querySelector<HTMLElement>('a')?.focus({ preventScroll: true });
            }
          },
          { injector: this.injector },
        );
      },
      { injector: this.injector },
    );
  }

  protected showDetails(): void {
    const reference = this.list.first.error()?.correlationId;

    this.problems.show({
      sentence: 'Activity couldn’t be loaded.',
      when: new Date(),
      reference: reference ? formatReference(reference) : null,
    });
  }
}
