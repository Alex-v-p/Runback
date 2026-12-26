import {
  ChangeDetectionStrategy,
  Component,
  booleanAttribute,
  ElementRef,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
} from '@angular/core';

import type { Load } from '../../core/api/load';
import { ERROR_TEXT } from '../../core/format/errors';
import { keepFocusIn } from '../../core/keyboard/focus';
import { Button } from './button';
import { Icon } from './icon';
import { PartFailedLine, problemOf } from './part-failed-line';
import { ShapeKind, Shapes } from './shapes';
import { StatePanel } from './state-panel';

const READ_OUT_AFTER_MS = 1_000;

const PAGE_FAILED = 'This page couldn’t be loaded';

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

    <!-- Always there: a region that arrives with its words is often not read out. -->
    <span class="sr-only" role="alert">{{ failure() }}</span>

    @switch (load().phase()) {
      @case ('ready') {
        <ng-content />
      }

      @case ('failed') {
        @if (part()) {
          <app-part-failed-line
            [text]="partText()"
            [problem]="problem()"
            (tryAgain)="load().reload()"
          />
        } @else {
          <app-state-panel icon="alert" [heading]="failedHeading()" [text]="failedText()">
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
  readonly load = input.required<
    Pick<Load<unknown>, 'phase' | 'reload'> & Partial<Pick<Load<unknown>, 'error'>>
  >();

  /** A part that offers "See details" beside Try again. */
  readonly details = input(false, { transform: booleanAttribute });

  readonly shapes = input<ShapeKind>('rows');

  readonly count = input(3);

  /** The name of the part, which starts S-8: "<Part> couldn’t be loaded." */
  readonly part = input('');

  /** The words of a page that failed, where a page has its own. */
  readonly failedHeading = input(PAGE_FAILED);

  readonly failedText = input<string>(ERROR_TEXT.pageFailedRest);

  /** See details on a page that failed. */
  readonly detailsAsked = output<void>();

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  protected readonly partText = computed(() => ERROR_TEXT.partFailed(this.part()));

  protected readonly problem = computed(() =>
    this.details() ? problemOf(this.partText(), this.load().error?.() ?? null) : null,
  );

  protected readonly readOut = signal('');

  protected readonly failure = computed(() =>
    !this.part() && this.load().phase() === 'failed' ? this.failedHeading() : '',
  );

  constructor() {
    // A button of a failed or slow load also leaves when a look by itself gets an answer. An
    // effect runs before the view follows, so the button still has the focus here.
    effect(() => {
      this.load().phase();
      keepFocusIn(this.host);
    });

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
