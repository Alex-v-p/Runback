import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  inject,
  input,
  output,
} from '@angular/core';

import { ApiError, NO_ANSWER, isNoAnswerStatus } from '../../core/api/api-error';
import { keepFocusIn } from '../../core/keyboard/focus';
import { ProblemReport, Report } from '../../core/messages/report';
import { formatReference } from '../../core/messages/save-failure';
import { Button } from './button';
import { Icon } from './icon';

/**
 * A part of a page that couldn't be loaded or looked up: a grey triangle and normal words, never
 * red, because nothing of the owner went wrong.
 */
@Component({
  selector: 'app-part-failed-line',
  imports: [Button, Icon],
  template: `
    <span class="flex min-w-0 flex-1 basis-52 gap-2" role="status">
      <app-icon class="text-muted" name="alert" [size]="18" />

      <span>{{ text() }}</span>
    </span>

    <button appButton type="button" size="small" (click)="press()">
      <app-icon name="refresh" [size]="18" />
      Try again
    </button>

    @if (problem(); as report) {
      <button appButton="quiet" type="button" size="small" (click)="problems.show(report)">
        See details
      </button>
    }
  `,
  host: { class: 'flex flex-wrap items-center gap-x-3 gap-y-2 text-control font-normal' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class PartFailedLine {
  readonly text = input.required<string>();

  /** Set when Runback answered with a failure: then there is something for "See details". */
  readonly problem = input<Report | null>(null);

  readonly tryAgain = output<void>();

  protected readonly problems = inject(ProblemReport);

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  protected press(): void {
    // The line leaves while it tries again; what holds it stays.
    keepFocusIn(this.host.parentElement);
    this.tryAgain.emit();
  }
}

/** Null when Runback was away or didn't answer: there is nothing to show then. */
export function problemOf(sentence: string, error: ApiError | null): Report | null {
  if (!error || error.code === NO_ANSWER || error.code === 'too_slow') {
    return null;
  }

  if (isNoAnswerStatus(error.status)) {
    return null;
  }

  const reference = error.correlationId ? formatReference(error.correlationId) : null;

  return { sentence, when: new Date(), reference };
}
