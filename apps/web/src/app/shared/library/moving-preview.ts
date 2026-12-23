import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  computed,
  inject,
  input,
  signal,
} from '@angular/core';
import { DOCUMENT } from '@angular/common';
import { Subscription } from 'rxjs';

import { ApiClient } from '../../core/api/api-client';
import { API_BASE_PATH } from '../../core/api/api-config';
import { formatPosition } from '../../core/format/durations';
import { Icon } from '../ui/icon';
import { SeekSheets, frameAt } from './seek';

const MOUSE_RESTS_MS = 500;

/** In a row that scrolls sideways a finger holds this long first; without that the row scrolls. */
const FINGER_HOLDS_MS = 300;

const DRAG_PX = 10;

const NARROW_PX = 160;

/**
 * Frames that follow the place of the mouse or finger on a still, with the time. It opens nothing.
 * Without pictures nothing moves and nothing is said; with less motion there is no preview.
 */
@Component({
  selector: 'app-moving-preview',
  imports: [Icon],
  templateUrl: './moving-preview.html',
  host: {
    class: 'absolute inset-0 block touch-pan-y',
    '(pointerenter)': 'onEnter($event)',
    '(pointermove)': 'onMove($event)',
    '(pointerleave)': 'onLeave($event)',
    '(click)': 'onClick($event)',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class MovingPreview {
  readonly contentId = input.required<string>();

  readonly lengthMs = input.required<number>();

  /** The card stands in a row that scrolls sideways. */
  readonly holdFirst = input(false);

  private readonly api = inject(ApiClient);

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  private readonly view = inject(DOCUMENT).defaultView;

  private readonly sheets = signal<SeekSheets | null>(null);

  private readonly loadedImages = signal<ReadonlySet<number>>(new Set());

  /** How far across the picture, or null while there is no preview. */
  private readonly share = signal<number | null>(null);

  protected readonly underFinger = signal(false);

  protected readonly narrow = signal(false);

  protected readonly frame = computed(() => {
    const share = this.share();
    const sheets = this.sheets();

    return share === null || !sheets ? null : frameAt(sheets, this.lengthMs(), share);
  });

  protected readonly picture = computed(() => {
    const frame = this.frame();

    if (frame?.kind !== 'frame' || !this.loadedImages().has(frame.sheet)) {
      return null;
    }

    const { column, row, columns, rows } = frame;

    return {
      image: `url("${this.sheetUrl(frame.sheet)}")`,
      size: `${columns * 100}% ${rows * 100}%`,
      position: `${cellPosition(column, columns)}% ${cellPosition(row, rows)}%`,
    };
  });

  protected readonly time = computed(() => {
    const frame = this.frame();

    return frame?.kind === 'frame' ? formatPosition(frame.atMs) : '';
  });

  protected readonly linePercent = computed(() => (this.share() ?? 0) * 100);

  private timer: ReturnType<typeof setTimeout> | undefined;

  private request: Subscription | undefined;

  private touch: { x: number; y: number; dragging: boolean; held: boolean } | null = null;

  private dragged = false;

  private mouseX = 0;

  constructor() {
    const start = (event: TouchEvent) => this.onTouchStart(event);
    const move = (event: TouchEvent) => this.onTouchMove(event);
    const end = () => this.onTouchEnd();

    this.host.addEventListener('touchstart', start, { passive: true });
    // Not passive: while the finger goes through the frames, the page must not scroll.
    this.host.addEventListener('touchmove', move, { passive: false });
    this.host.addEventListener('touchend', end);
    this.host.addEventListener('touchcancel', end);

    inject(DestroyRef).onDestroy(() => {
      this.stop();
      this.request?.unsubscribe();
      this.host.removeEventListener('touchstart', start);
      this.host.removeEventListener('touchmove', move);
      this.host.removeEventListener('touchend', end);
      this.host.removeEventListener('touchcancel', end);
    });
  }

  protected onEnter(event: PointerEvent): void {
    if (event.pointerType !== 'mouse' || this.lessMotion()) {
      return;
    }

    this.mouseX = event.clientX;
    this.timer = setTimeout(() => this.show(this.mouseX, false), MOUSE_RESTS_MS);
  }

  protected onMove(event: PointerEvent): void {
    if (event.pointerType !== 'mouse') {
      return;
    }

    this.mouseX = event.clientX;

    if (this.share() !== null) {
      this.follow(event.clientX);
    }
  }

  protected onLeave(event: PointerEvent): void {
    if (event.pointerType === 'mouse') {
      this.stop();
    }
  }

  /** The click that ends a drag opens nothing. */
  protected onClick(event: Event): void {
    if (this.dragged) {
      event.preventDefault();
      event.stopPropagation();
      this.dragged = false;
    }
  }

  private onTouchStart(event: TouchEvent): void {
    const { clientX, clientY } = event.touches[0];

    this.dragged = false;

    if (this.lessMotion()) {
      return;
    }

    const touch = { x: clientX, y: clientY, dragging: false, held: !this.holdFirst() };

    this.touch = touch;

    if (this.holdFirst()) {
      this.timer = setTimeout(() => (touch.held = true), FINGER_HOLDS_MS);
    }
  }

  private onTouchMove(event: TouchEvent): void {
    const touch = this.touch;

    if (!touch) {
      return;
    }

    const { clientX, clientY } = event.touches[0];
    const across = Math.abs(clientX - touch.x);
    const down = Math.abs(clientY - touch.y);

    if (!touch.dragging) {
      if (across < DRAG_PX || across < down) {
        return;
      }

      // Moved before the hold ended: the row scrolls.
      if (!touch.held) {
        this.onTouchEnd();

        return;
      }

      touch.dragging = true;
      this.dragged = true;
      this.show(clientX, true);
    }

    event.preventDefault();
    this.follow(clientX);
  }

  private onTouchEnd(): void {
    this.touch = null;
    this.stop();
  }

  private show(x: number, underFinger: boolean): void {
    this.underFinger.set(underFinger);
    this.narrow.set(this.host.offsetWidth < NARROW_PX);
    this.follow(x);
    this.request ??= this.api.get<SeekSheets>(`/media/${this.contentId()}/seek-sheets`).subscribe({
      next: (sheets) => {
        this.sheets.set(sheets);
        this.loadImageHere();
      },
      // The still stays; the next rest asks again.
      error: () => (this.request = undefined),
    });
  }

  private follow(x: number): void {
    const box = this.host.getBoundingClientRect();

    this.share.set(box.width > 0 ? Math.min(1, Math.max(0, (x - box.left) / box.width)) : 0);
    this.loadImageHere();
  }

  private stop(): void {
    clearTimeout(this.timer);
    this.share.set(null);
  }

  /** A sheet shows only once it is there, so no half picture flashes. */
  private loadImageHere(): void {
    const frame = this.frame();

    if (frame?.kind !== 'frame' || this.loadedImages().has(frame.sheet) || !this.view) {
      return;
    }

    const image = new this.view.Image();
    const sheet = frame.sheet;

    image.onload = () => this.loadedImages.update((loaded) => new Set([...loaded, sheet]));
    image.src = this.sheetUrl(sheet);
  }

  private sheetUrl(index: number): string {
    return `${API_BASE_PATH}/media/${this.contentId()}/seek-sheets/${index}`;
  }

  private lessMotion(): boolean {
    return this.view?.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
  }
}

/** The CSS position of one cell of a grid of equal pictures, in percent. */
function cellPosition(index: number, count: number): number {
  return count > 1 ? (index / (count - 1)) * 100 : 0;
}
