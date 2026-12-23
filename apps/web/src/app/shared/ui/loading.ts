import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  input,
  output,
  signal,
} from '@angular/core';

import type { Load } from '../../core/api/load';
import { ERROR_TEXT } from '../../core/format/errors';
import { Button } from './button';
import { Icon } from './icon';
import { PartFailedLine } from './part-failed-line';
import { ShapeKind, Shapes } from './shapes';
import { StatePanel } from './state-panel';

const READ_OUT_AFTER_MS = 1_000;

/**
 * Draws a `createLoad` (rule 381): nothing, grey shapes, after 10 seconds a line with Try again,
 * after 60 the error text, then the content. With `part` it is one part of a page, and only that
 * part shows the failure.
 */
@Component({
  selector: 'app-loading',
  imports: [Button, Icon, PartFailedLine, Shapes, StatePanel],
  template: `
    <span class="sr-only" role="status">{{ readOut() }}</span>

    @switch (load().phase()) {
      @case ('ready') {
        <ng-content />
      }

      @case ('failed') {
        @if (part()) {
          <app-part-failed-line [text]="partText()" (tryAgain)="load().reload()" />
        } @else {
          <app-state-panel icon="alert" heading="This page couldn’t be loaded" [text]="pageText">
            <button appButton type="button" (click)="load().reload()">
              <app-icon name="refresh" [size]="18" />
              Try again
            </button>

            <button appButton="quiet" type="button" (click)="detailsAsked.emit()">
              See details
            </button>
          </app-state-panel>
        }
      }

      @case ('slow') {
        <div class="mb-4 flex flex-wrap items-center gap-x-3 gap-y-2 text-muted">
          <span class="flex-1" role="status">This takes longer than usual.</span>

          <button appButton type="button" size="small" (click)="load().reload()">
            <app-icon name="refresh" [size]="18" />
            Try again
          </button>
        </div>

        <app-shapes [kind]="shapes()" [count]="count()" />
      }

      @case ('shapes') {
        <app-shapes [kind]="shapes()" [count]="count()" />
      }
    }
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Loading {
  readonly load = input.required<Load<unknown>>();

  readonly shapes = input<ShapeKind>('rows');

  readonly count = input(3);

  /** The name of the part, which starts S-8: "<Part> couldn’t be loaded." */
  readonly part = input('');

  /** See details on a page that failed. */
  readonly detailsAsked = output<void>();

  protected readonly pageText = 'Your files and everything you saved are fine.';

  protected readonly partText = computed(() => ERROR_TEXT.partFailed(this.part()));

  protected readonly readOut = signal('');

  constructor() {
    // "Loading" is read out only when it takes a while (rule 168).
    effect((onCleanup) => {
      const phase = this.load().phase();

      if (phase !== 'waiting' && phase !== 'shapes') {
        this.readOut.set('');

        return;
      }

      const timer = setTimeout(() => this.readOut.set('Loading'), READ_OUT_AFTER_MS);

      onCleanup(() => clearTimeout(timer));
    });
  }
}
