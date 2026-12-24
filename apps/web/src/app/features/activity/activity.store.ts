/**
 * The list of one visit: the words and filters of the address, the lines that fit them and the
 * days they stand in.
 */

import { Injectable, computed, effect, inject, signal, untracked } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router } from '@angular/router';
import { Observable, map } from 'rxjs';

import { ActivityQuery, addresses } from '../../core/addresses/addresses';
import { ApiClient } from '../../core/api/api-client';
import type { components } from '../../core/api/generated/schema';
import { dayHeading, dayKey, searchWords } from '../../shared/activity-line/activity-words';
import { ListPart, createLongList } from '../../shared/long-list/long-list';
import { apiQuery, filterCount, readQuery, searchedWords } from './activity-page/activity-query';

export type ActivityItem = components['schemas']['ActivityListItem'];
type ActivityPage = components['schemas']['ActivityPage'];

export interface Day {
  key: string;
  heading: string;
  lines: ActivityItem[];
}

/** The server says so about a thing it can't read in `about`. */
const UNKNOWN_STATUSES = new Set([400, 404, 422]);

@Injectable()
export class ActivityStore {
  private readonly api = inject(ApiClient);

  private readonly router = inject(Router);

  private readonly route = inject(ActivatedRoute);

  readonly query = toSignal(this.route.queryParams.pipe(map(readQuery)), {
    initialValue: readQuery(this.route.snapshot.queryParams),
  });

  /** The entry of the address, when one is open. */
  readonly entryId = toSignal(
    this.route.paramMap.pipe(map((params) => params.get('entryId'))),
    { initialValue: this.route.snapshot.paramMap.get('entryId') },
  );

  /** From a link to an entry the list starts at its day, until the newer ones are asked for. */
  private readonly around = signal(this.route.snapshot.paramMap.get('entryId'));

  readonly startsInThePast = computed(() => this.around() !== null);

  /** A link named something that Runback doesn't know. */
  readonly unknownLink = signal(false);

  /** What the list is of: the filters, and the words from two letters. */
  private readonly subject = computed(() => {
    const query = this.query();

    return JSON.stringify({ ...query, q: searchedWords(query) || undefined });
  });

  readonly list = createLongList<ActivityItem>({
    fetch: (cursor, limit) => this.fetch(cursor, limit),
    idOf: (line) => line.id,
    key: () => `activity:${this.subject()}`,
  });

  readonly filters = computed(() => filterCount(this.query()));

  readonly narrowed = computed(() => this.filters() > 0 || searchedWords(this.query()) !== '');

  readonly words = computed(() => searchWords(searchedWords(this.query())));

  /** Only the first part says it, and only with a search or filter. */
  readonly total = computed(() => (this.narrowed() ? (this.list.first.value()?.total ?? null) : null));

  /** For the headings and labels; moves with every look. */
  readonly now = computed(() => this.list.first.loadedAt() ?? new Date());

  readonly days = computed<Day[]>(() => {
    const now = this.now();
    const days: Day[] = [];

    for (const line of this.list.items()) {
      const key = dayKey(line.occurred_at);
      let day = days.at(-1);

      if (day?.key !== key) {
        day = { key, heading: dayHeading(line.occurred_at, now), lines: [] };
        days.push(day);
      }

      day.lines.push(line);
    }

    return days;
  });

  constructor() {
    let shown = untracked(this.subject);

    effect(() => {
      const subject = this.subject();

      if (subject !== shown) {
        shown = subject;
        untracked(() => this.list.restart());
      }
    });

    effect(() => {
      const failure = this.list.first.error();

      untracked(() => {
        if (failure && this.query().about && UNKNOWN_STATUSES.has(failure.status)) {
          this.unknownLink.set(true);
          this.change({ about: undefined }, { replace: true });
        }
      });
    });
  }

  /** Puts words or filters in the address; the list follows. */
  change(patch: Partial<ActivityQuery>, { replace = false } = {}): void {
    const { commands, queryParams } = addresses.activity({ ...this.query(), ...patch });

    void this.router.navigate(commands, { queryParams, replaceUrl: replace });
  }

  clearFilters(): void {
    this.change({
      when: undefined,
      kind: undefined,
      about: undefined,
      who: undefined,
      result: undefined,
    });
  }

  showNewer(): void {
    this.around.set(null);
    this.list.restart();
  }

  private fetch(cursor: string | null, limit: number): Observable<ListPart<ActivityItem>> {
    return this.api
      .get<ActivityPage>('/activity', {
        ...apiQuery(this.query(), new Date()),
        around: cursor === null ? this.around() : null,
        cursor,
        limit,
      })
      .pipe(map(({ items, next_cursor, total }) => ({ items, next_cursor, total })));
  }
}
