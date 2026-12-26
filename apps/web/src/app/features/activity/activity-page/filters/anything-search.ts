/** The search under "Anything": one thing whose lines the list then shows. */

import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';
import { Observable, forkJoin, map, of } from 'rxjs';

import { ApiClient } from '../../../../core/api/api-client';
import type { components } from '../../../../core/api/generated/schema';
import { createLoad } from '../../../../core/api/load';
import { Button } from '../../../../shared/ui/button';
import { Icon } from '../../../../shared/ui/icon';
import type { IconName } from '../../../../shared/ui/icon-paths';
import { Shapes } from '../../../../shared/ui/shapes';

type Hit = components['schemas']['QuickOpenHit'];
type Source = components['schemas']['LibrarySource'];

export interface Thing {
  /** As in `about=` (rule 89). */
  about: string;
  name: string;
}

interface Row extends Thing {
  line: string;
  icon: IconName;
}

interface Group {
  heading: string;
  rows: Row[];
}

interface Found {
  groups: Group[];
  /** The server had hits that aren't listed, so nothing can be said about the name. */
  leftOut: boolean;
}

const PER_GROUP = 5;

/** The most that Quick open gives, for all kinds together. */
const MOST_HITS = 50;

const TYPING_PAUSE_MS = 300;

@Component({
  selector: 'app-anything-search',
  imports: [Button, Icon, Shapes],
  template: `
    <div class="relative mb-2">
      <app-icon
        class="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted"
        name="search"
        [size]="18"
      />

      <input
        #field
        type="text"
        class="min-h-11 w-full min-w-60 rounded-control border border-edge bg-surface pl-10 pr-3
          text-body text-text placeholder:text-subtle"
        aria-label="Game, folder or file"
        placeholder="Game, folder or file"
        [value]="typedWords()"
        (input)="type(field.value)"
      />
    </div>

    @if (chosen(); as chosen) {
      <button
        type="button"
        class="flex min-h-9 w-full cursor-pointer items-center gap-3 rounded-control border-0
          bg-accentsoft px-3 py-1 text-left text-control text-text"
        aria-pressed="true"
        (click)="picked.emit(chosen)"
      >
        <span class="min-w-0 flex-1 wrap-anywhere">{{ chosen.name }}</span>

        <app-icon class="text-accent" name="check" [size]="16" />
      </button>
    }

    @if (searched()) {
      @switch (results.phase()) {
        @case ('ready') {
          @for (group of results.value()?.groups; track group.heading) {
            <h3 class="px-3 pb-1 pt-2 text-small text-muted">{{ group.heading }}</h3>

            @for (row of group.rows; track row.about) {
              <button
                type="button"
                class="flex min-h-11 w-full cursor-pointer items-center gap-3 rounded-control
                  border-0 bg-transparent px-3 py-1 text-left text-text hover:bg-surface"
                (click)="picked.emit({ about: row.about, name: row.name })"
              >
                <app-icon class="text-muted" [name]="row.icon" [size]="16" />

                <span class="min-w-0 flex-1">
                  <span class="block text-control wrap-anywhere">{{ row.name }}</span>
                  <span class="block text-small text-muted wrap-anywhere">{{ row.line }}</span>
                </span>
              </button>
            }
          } @empty {
            @if (!results.value()?.leftOut) {
              <p class="px-3 py-2 text-control text-muted" role="status">
                Nothing is called “{{ searched() }}”.
              </p>
            }
          }
        }

        @case ('failed') {
          <div class="flex flex-col items-start gap-2 px-3 py-2 text-control">
            <span role="status">The names couldn’t be loaded.</span>

            <button appButton type="button" size="small" (click)="results.reload()">
              <app-icon name="refresh" [size]="18" />
              Try again
            </button>
          </div>
        }

        @case ('waiting') {}

        @default {
          <app-shapes kind="lines" [count]="3" />
        }
      }
    }
  `,
  host: { class: 'flex flex-col' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AnythingSearch {
  readonly chosen = input<Thing | null>(null);

  readonly picked = output<Thing>();

  private readonly api = inject(ApiClient);

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  protected readonly typedWords = signal('');

  /** What is searched for, a moment after the last key. */
  protected readonly searched = signal('');

  private pause: ReturnType<typeof setTimeout> | undefined;

  private readonly sources = signal<Source[] | null>(null);

  protected readonly results = createLoad(() => this.search());

  constructor() {
    const injector = inject(Injector);

    // The cursor stands in the field when the menu opens.
    afterNextRender(() => this.host.querySelector('input')?.focus(), { injector });
    inject(DestroyRef).onDestroy(() => clearTimeout(this.pause));
  }

  protected type(text: string): void {
    this.typedWords.set(text);
    clearTimeout(this.pause);

    this.pause = setTimeout(() => {
      this.searched.set(text.trim());
      this.results.restart();
    }, TYPING_PAUSE_MS);
  }

  private search(): Observable<Found> {
    const words = this.searched();

    if (!words) {
      return of({ groups: [], leftOut: false });
    }

    const known = this.sources();
    const sources = known ? of(known) : this.api.get<Source[]>('/library/sources');

    const hits = this.api.get<Hit[]>('/library/quick-open', { q: words, limit: MOST_HITS });

    return forkJoin([hits, sources]).pipe(
      map(([answer, found]) => {
        this.sources.set(found);

        const leftOut =
          answer.length === MOST_HITS || answer.some((hit) => hit.kind === 'recording');

        return { groups: groupsOf(words, answer, found), leftOut };
      }),
    );
  }
}

// ASSUMPTION(anything-names): the server finds no playthroughs or files by name for this yet (a
// recording it finds has no file id to ask Activity with), so those two groups are left out.
function groupsOf(words: string, hits: Hit[], sources: Source[]): Group[] {
  const keys = new Map(sources.map((source) => [source.display_name, source.key]));
  const games: Row[] = [];
  const folders: Row[] = [];
  const searches: Row[] = [];

  for (const hit of hits) {
    if (hit.kind === 'game') {
      games.push({ about: `game:${hit.id}`, name: hit.title, line: 'Game', icon: 'games' });
    } else if (hit.kind === 'saved_search') {
      searches.push({
        about: `search:${hit.id}`,
        name: hit.title,
        line: 'Saved search',
        icon: 'search',
      });
    } else if (hit.kind === 'folder') {
      const key = hit.source_name ? keys.get(hit.source_name) : undefined;
      const path = hit.path ?? '';
      const above = path.split('/').slice(0, -1);

      if (key) {
        folders.push({
          about: `folder:${key}/${path}`,
          name: hit.title,
          line: [hit.source_name, ...above].join(' / '),
          icon: 'folder',
        });
      }
    }
  }

  return [
    { heading: 'Games', rows: games },
    { heading: 'Folders', rows: folders },
    { heading: 'Sources and years', rows: sourceRows(words, sources) },
    { heading: 'Saved searches', rows: searches },
  ]
    .map((group) => ({ ...group, rows: group.rows.slice(0, PER_GROUP) }))
    .filter((group) => group.rows.length > 0);
}

function sourceRows(words: string, sources: Source[]): Row[] {
  const wanted = words.toLowerCase();
  const rows: Row[] = [];

  for (const source of sources) {
    if (source.display_name.toLowerCase().includes(wanted)) {
      rows.push({
        about: `source:${source.key}`,
        name: source.display_name,
        line: 'Source',
        icon: 'folder',
      });
    }

    for (const { year } of source.datasets) {
      if (year !== null && String(year).includes(wanted)) {
        rows.push({
          about: `year:${source.key}/${year}`,
          name: String(year),
          line: `${source.display_name}, year`,
          icon: 'folder',
        });
      }
    }
  }

  return rows;
}
