/**
 * The list of one visit: the words and filters of the address, the lines that fit them and the
 * days they stand in.
 */

import { Location } from '@angular/common';
import { Injectable, computed, effect, inject, signal, untracked } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, NavigationEnd, Router } from '@angular/router';
import { Observable, catchError, forkJoin, map, tap, throwError } from 'rxjs';

import { ActivityQuery, addresses } from '../../core/addresses/addresses';
import { ApiClient } from '../../core/api/api-client';
import { ApiError } from '../../core/api/api-error';
import type { components } from '../../core/api/generated/schema';
import { dayHeading, dayKey, searchWords } from '../../shared/activity-line/activity-words';
import { ListPart, createLongList } from '../../shared/long-list/long-list';
import {
  FROM_THE_LIST,
  apiQuery,
  filterCount,
  readQuery,
  searchedWords,
} from './activity-page/activity-query';

export type ActivityItem = components['schemas']['ActivityListItem'];
type ActivityPage = components['schemas']['ActivityPage'];

export interface Day {
  key: string;
  heading: string;
  lines: ActivityItem[];
}

/** As many newer lines as one press adds, and as many lines as one look at them asks for. */
const NEWER_AT_ONCE = 60;

@Injectable()
export class ActivityStore {
  private readonly api = inject(ApiClient);

  private readonly router = inject(Router);

  private readonly route = inject(ActivatedRoute);

  private readonly location = inject(Location);

  readonly query = toSignal(this.route.queryParams.pipe(map(readQuery)), {
    initialValue: readQuery(this.route.snapshot.queryParams),
  });

  /** The entry of the address, when one is open. */
  readonly entryId = toSignal(this.route.paramMap.pipe(map((params) => params.get('entryId'))), {
    initialValue: this.route.snapshot.paramMap.get('entryId'),
  });

  /** From a link to an entry the list starts at its day, until the filters change. */
  private readonly around = signal(this.linkedEntry());

  readonly startsInThePast = computed(() => this.around() !== null);

  /** Lines above that start, newest first. */
  private readonly newer = signal<ActivityItem[]>([]);

  /** Where the next newer lines start; null once the newest is there. */
  private readonly newerCursor = signal<string | null>(null);

  readonly hasNewer = computed(() => this.newerCursor() !== null);

  readonly loadingNewer = signal(false);

  readonly newerFailed = signal(false);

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
    key: () => `activity:${this.around() ?? ''}:${this.subject()}`,
  });

  /** Everything on screen. */
  readonly lines = computed(() => {
    const newer = this.newer();
    const shown = new Set(newer.map((line) => line.id));

    return [...newer, ...this.list.items().filter((line) => !shown.has(line.id))];
  });

  readonly filters = computed(() => filterCount(this.query()));

  readonly narrowed = computed(() => this.filters() > 0 || searchedWords(this.query()) !== '');

  readonly words = computed(() => searchWords(searchedWords(this.query())));

  /** Only the first part says it, and only with a search or filter. */
  readonly total = computed(() =>
    this.narrowed() ? (this.list.first.value()?.total ?? null) : null,
  );

  /** For the headings and labels; moves with every look. */
  readonly now = computed(() => this.list.first.loadedAt() ?? new Date());

  readonly days = computed<Day[]>(() => {
    const now = this.now();
    const days: Day[] = [];

    for (const line of this.lines()) {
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
        untracked(() => this.startAtTheTop());
      }
    });

    effect(() => {
      const failure = this.list.first.error();

      untracked(() => {
        if (failure?.code === 'unknown_about' && this.query().about) {
          this.unknownLink.set(true);
          this.change({ about: undefined }, { replace: true });
        }
      });
    });

    // Labels and second lines can change later, also above the start.
    effect(() => {
      this.list.first.loadedAt();
      untracked(() => this.lookAtNewer());
    });

    // Activity from the main menu is a new visit, also while an entry is open.
    this.router.events.pipe(takeUntilDestroyed()).subscribe((event) => {
      const state = this.router.currentNavigation()?.extras.state;

      if (event instanceof NavigationEnd && state?.['mainMenu'] && this.around()) {
        this.startAtTheTop();
      }
    });
  }

  /** The entry of an address that a link or typing led to, not a line of this list. */
  private linkedEntry(): string | null {
    const state = this.location.getState() as Partial<typeof FROM_THE_LIST> | null;

    return state?.fromList ? null : this.route.snapshot.paramMap.get('entryId');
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

  /** Adds the next newer lines above the start. */
  loadNewer(): void {
    const cursor = this.newerCursor();

    if (cursor === null || this.loadingNewer()) {
      return;
    }

    const subject = this.subject();

    this.loadingNewer.set(true);
    this.newerFailed.set(false);

    this.api
      .get<ActivityPage>('/activity', {
        ...apiQuery(this.query(), new Date()),
        cursor,
        sort: 'oldest',
        limit: NEWER_AT_ONCE,
      })
      .subscribe({
        next: ({ items, next_cursor }) => {
          if (subject === this.subject() && this.around() !== null) {
            this.newer.update((newer) => [...[...items].reverse(), ...newer]);
            this.newerCursor.set(next_cursor ?? null);
          }

          this.loadingNewer.set(false);
        },
        error: () => {
          this.loadingNewer.set(false);
          // A failure for filters that are gone is no news.
          this.newerFailed.set(subject === this.subject() && this.around() !== null);
        },
      });
  }

  private startAtTheTop(): void {
    this.around.set(null);
    this.newer.set([]);
    this.newerCursor.set(null);
    this.newerFailed.set(false);
    this.list.restart();
  }

  private lookAtNewer(): void {
    const ids = this.newer().map((line) => line.id);

    if (ids.length === 0) {
      return;
    }

    const parts = [];

    for (let from = 0; from < ids.length; from += NEWER_AT_ONCE) {
      const id = ids.slice(from, from + NEWER_AT_ONCE);

      parts.push(this.api.get<Partial<ActivityItem>[]>('/activity/lines', { id }));
    }

    forkJoin(parts).subscribe({
      next: (answers) => {
        const latest = new Map(answers.flat().map((line) => [line.id, line]));

        this.newer.update((newer) => newer.map((line) => ({ ...line, ...latest.get(line.id) })));
      },
      // The list says when Runback can't be reached; these lines stay as they were.
      error: () => {},
    });
  }

  private fetch(cursor: string | null, limit: number): Observable<ListPart<ActivityItem>> {
    const around = cursor === null ? this.around() : null;

    return this.api
      .get<ActivityPage>('/activity', {
        ...apiQuery(this.query(), new Date()),
        around,
        cursor,
        limit,
      })
      .pipe(
        tap(({ newer_cursor }) => {
          // A later look says it again; what was loaded above has moved it on since.
          if (around && this.newer().length === 0) {
            this.newerCursor.set(newer_cursor ?? null);
          }
        }),
        map(({ items, next_cursor, total }) => ({ items, next_cursor, total })),
        catchError((error: unknown) => {
          // No entry of that number: the ordinary list, beside which the entry says so.
          if (around && error instanceof ApiError && error.status === 404) {
            this.around.set(null);

            return this.fetch(cursor, limit);
          }

          return throwError(() => error);
        }),
      );
  }
}
