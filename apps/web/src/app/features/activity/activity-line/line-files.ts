/** The first three files of a line, under it. Loaded when the line is opened. */

import {
  ChangeDetectionStrategy,
  Component,
  Injector,
  OnInit,
  inject,
  input,
  runInInjectionContext,
} from '@angular/core';
import { RouterLink } from '@angular/router';
import { Observable, forkJoin, map, of } from 'rxjs';

import { Address, addresses } from '../../../core/addresses/addresses';
import { ApiClient } from '../../../core/api/api-client';
import type { components } from '../../../core/api/generated/schema';
import { Load, createLoad } from '../../../core/api/load';
import { fileStillUrl } from '../../../shared/library/pictures';
import { Loading } from '../../../shared/ui/loading';
import { fileAddress, pictureFileId, pictureOfName } from './line-subject';

type ListItem = components['schemas']['ActivityListItem'];
type FoundFile = components['schemas']['FoundFile'];

export const FIRST_FILES = 3;

interface Row {
  id: string;
  name: string;
  /** Null for a change that isn't a file, such as one of several to playthroughs. */
  address: Address | null;
  picture: string;
}

@Component({
  selector: 'app-activity-line-files',
  imports: [Loading, RouterLink],
  template: `
    @if (load; as load) {
      <app-loading [load]="load" shapes="lines" part="The files">
        <ul class="flex flex-col gap-2 desktop:flex-row desktop:flex-wrap desktop:gap-6">
          @for (row of load.value() ?? []; track row.id) {
            <li class="flex min-w-0 items-center gap-3 text-control">
              @if (row.picture) {
                <img
                  class="aspect-video w-16 shrink-0 rounded-length object-cover"
                  alt=""
                  loading="lazy"
                  [src]="row.picture"
                  (error)="hide($event)"
                />
              }

              @if (row.address; as address) {
                <a
                  class="relative z-10 inline-flex min-h-9 items-center text-text no-underline
                    wrap-anywhere phone:min-h-11"
                  [routerLink]="address.commands"
                  [queryParams]="address.queryParams"
                >
                  {{ row.name }}
                </a>
              } @else {
                <span class="wrap-anywhere">{{ row.name }}</span>
              }
            </li>
          }
        </ul>
      </app-loading>
    }
  `,
  host: { class: 'block w-full' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ActivityLineFiles implements OnInit {
  readonly line = input.required<ListItem>();

  protected load: Load<Row[]> | null = null;

  private readonly api = inject(ApiClient);

  private readonly injector = inject(Injector);

  ngOnInit(): void {
    this.load = runInInjectionContext(this.injector, () => createLoad(() => this.request()));
  }

  /** A picture that can't be made leaves its place. */
  protected hide(event: Event): void {
    (event.target as HTMLImageElement).hidden = true;
  }

  private request(): Observable<Row[]> {
    const line = this.line();
    const added = line.action === 'scan.finished' ? Number(line.changes?.['added'] ?? 0) : 0;

    // New files come first: a check saves no part for them.
    const found = added
      ? this.api
          .get<{ items: FoundFile[] }>(`/activity/${line.id}/new-files`, { limit: FIRST_FILES })
          .pipe(map((page) => page.items.map(foundRow)))
      : of([]);

    const parts = line.part_count
      ? this.api
          .get<{ items: ListItem[] }>('/activity', {
            parent_id: line.id,
            sort: 'oldest',
            limit: FIRST_FILES,
          })
          .pipe(map((page) => page.items.map(partRow)))
      : of([]);

    return forkJoin([found, parts]).pipe(
      map(([first, rest]) => [...first, ...rest].slice(0, FIRST_FILES)),
    );
  }
}

// ASSUMPTION(view-entry): the page of a file takes a new video on to the player.
function foundRow(file: FoundFile): Row {
  const picture = pictureOfName(file.name) ? fileStillUrl(file.id) : '';

  return { id: file.id, name: file.name, address: addresses.view(file.id), picture };
}

function partRow(part: ListItem): Row {
  const file = fileAddress(part);
  const pictureId = pictureFileId(part);

  return {
    id: part.id,
    name: file?.name ?? part.target_label ?? part.title,
    address: file?.address ?? null,
    picture: pictureId ? fileStillUrl(pictureId) : '',
  };
}
