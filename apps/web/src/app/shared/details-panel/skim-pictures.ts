import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { addresses } from '../../core/addresses/addresses';
import { ApiClient } from '../../core/api/api-client';
import { API_BASE_PATH } from '../../core/api/api-config';
import { formatPosition } from '../../core/format/durations';
import { WindowSize } from '../../core/navigation/window-size';
import { SeekSheets, frameAt } from '../library/seek';

const PICTURES = 9;

const PICTURES_ON_PHONE = 6;

interface SkimPicture {
  atMs: number;
  time: string;
  image: string | null;
  size: string;
  position: string;
}

/**
 * Pictures spread over a recording, each a way into the player at that second. Without the pictures
 * nothing shows. They work while the source is away, because they are kept by Runback.
 */
@Component({
  selector: 'app-skim-pictures',
  imports: [RouterLink],
  template: `
    @if (pictures().length > 0) {
      <h3 class="pb-2 text-control font-semibold">Skim the recording</h3>

      <ul class="grid grid-cols-3 gap-1.5">
        @for (picture of pictures(); track picture.atMs) {
          <li>
            <a
              class="block text-text no-underline"
              [routerLink]="watch(picture.atMs).commands"
              [queryParams]="watch(picture.atMs).queryParams"
              [attr.aria-label]="'Go to ' + picture.time"
            >
              <span
                class="block aspect-video rounded-tick bg-side"
                [style.background-image]="picture.image"
                [style.background-size]="picture.size"
                [style.background-position]="picture.position"
              ></span>

              <span class="block text-small text-muted">{{ picture.time }}</span>
            </a>
          </li>
        }
      </ul>
    }
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SkimPictures {
  readonly recordingId = input.required<string>();

  readonly contentId = input.required<string>();

  readonly lengthMs = input.required<number>();

  private readonly api = inject(ApiClient);

  private readonly phone = inject(WindowSize).phone;

  private readonly sheets = signal<SeekSheets | null>(null);

  protected readonly pictures = computed<SkimPicture[]>(() => {
    const sheets = this.sheets();

    if (!sheets) {
      return [];
    }

    const count = this.phone() ? PICTURES_ON_PHONE : PICTURES;

    return Array.from({ length: count }, (_, index) => this.picture(sheets, index / count)).filter(
      (picture) => picture !== null,
    );
  });

  constructor() {
    effect((onCleanup) => {
      const contentId = this.contentId();

      this.sheets.set(null);

      const request = this.api.get<SeekSheets>(`/media/${contentId}/seek-sheets`).subscribe({
        next: (sheets) => this.sheets.set(sheets),
        // The panel is complete without them.
        error: () => undefined,
      });

      onCleanup(() => request.unsubscribe());
    });
  }

  protected watch(positionMs: number) {
    return addresses.watch(this.recordingId(), { positionMs });
  }

  private picture(sheets: SeekSheets, share: number): SkimPicture | null {
    const frame = frameAt(sheets, this.lengthMs(), share);

    if (frame.kind !== 'frame') {
      return null;
    }

    const { atMs, sheet, column, row, columns, rows } = frame;
    // The share of the length leaves a fraction just under the whole second.
    const placeMs = Math.round(atMs);
    const url = `${API_BASE_PATH}/media/${this.contentId()}/seek-sheets/${sheet}`;
    const place = (index: number, count: number) => (count > 1 ? (index / (count - 1)) * 100 : 0);

    return {
      atMs: placeMs,
      time: formatPosition(placeMs),
      image: `url("${url}")`,
      size: `${columns * 100}% ${rows * 100}%`,
      position: `${place(column, columns)}% ${place(row, rows)}%`,
    };
  }
}
