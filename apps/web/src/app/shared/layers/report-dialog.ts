import { ChangeDetectionStrategy, Component, ElementRef, inject, viewChild } from '@angular/core';

import { formatClock, formatDate } from '../../core/format/dates';
import { Clipboard } from '../../core/messages/clipboard';
import { ProblemReport, Report } from '../../core/messages/report';
import { Button } from '../ui/button';
import { Dialog } from './dialog';

/** "What went wrong", behind See details. */
@Component({
  selector: 'app-report-dialog',
  imports: [Button, Dialog],
  template: `
    @if (problems.report(); as report) {
      <app-dialog heading="What went wrong" (closed)="problems.close()">
        <div class="flex flex-col gap-2" #lines>
          <p>{{ report.sentence }}</p>

          <dl class="grid grid-cols-[auto_1fr] gap-x-8 gap-y-2">
            <dt class="text-muted">When</dt>
            <dd>{{ when(report) }}</dd>

            @if (report.reference) {
              <dt class="text-muted">Reference</dt>
              <dd>{{ report.reference }}</dd>
            }
          </dl>
        </div>

        <!-- ASSUMPTION(BE1): no Show in Activity, as a failure has no entry there yet. -->
        <button buttons appButton type="button" size="dialog" (click)="copy(report)">
          Copy details
        </button>

        <button buttons appButton="primary" type="button" size="dialog" (click)="problems.close()">
          Close
        </button>
      </app-dialog>
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ReportDialog {
  protected readonly problems = inject(ProblemReport);

  private readonly clipboard = inject(Clipboard);

  private readonly lines = viewChild<ElementRef<HTMLElement>>('lines');

  protected when(report: Report): string {
    const instant = report.when.toISOString();

    return `${formatDate(instant, 'long')}, ${formatClock(instant)}`;
  }

  protected async copy(report: Report): Promise<void> {
    const text = [
      report.sentence,
      `When: ${this.when(report)}`,
      report.reference ? `Reference: ${report.reference}` : '',
    ];
    const lines = this.lines()?.nativeElement;

    // Refused: the lines are selected, ready for Ctrl C.
    if (!(await this.clipboard.copyQuietly(text.filter(Boolean).join('\n'))) && lines) {
      lines.ownerDocument.getSelection()?.selectAllChildren(lines);
    }
  }
}
