/**
 * "Carry over to the new version?". ASSUMPTION(BE5b): no page opens it until the backend has a safe
 * Undo (step 12).
 */

import { ChangeDetectionStrategy, Component, computed, inject, input, output } from '@angular/core';

import { ApiClient } from '../../core/api/api-client';
import type { components } from '../../core/api/generated/schema';
import { Messages } from '../../core/messages/messages';
import { Dialog } from '../layers/dialog';
import { createDialogSave } from '../layers/dialog-save';
import { SaveFailedLine } from '../layers/save-failed-line';
import { Button } from '../ui/button';
import {
  CarryOverFacts,
  carriedFacts,
  carriedMessage,
  carryOverIntro,
  carryOverRows,
} from './carry-over';
import { LibraryUndo } from './undo';

type CarryOver = components['schemas']['CarryOver'];

@Component({
  selector: 'app-carry-over-dialog',
  imports: [Button, Dialog, SaveFailedLine],
  template: `
    <app-dialog
      heading="Carry over to the new version?"
      [busy]="save.busy()"
      (closed)="closed.emit()"
    >
      <p>{{ intro() }}</p>

      <dl class="grid grid-cols-[minmax(0,10rem)_1fr] gap-x-4 gap-y-2 text-control">
        @for (row of rows(); track row.label) {
          <dt class="text-muted">{{ row.label }}</dt>
          <dd>{{ row.value }}</dd>
        }
      </dl>

      @if (save.line()) {
        <app-save-failed-line
          [text]="save.line()"
          [withDetails]="save.withDetails()"
          (detailsAsked)="save.seeDetails()"
        />
      }

      <ng-container buttons>
        <button
          appButton
          type="button"
          size="dialog"
          data-safe
          [off]="save.busy()"
          (click)="closed.emit()"
        >
          Cancel
        </button>

        <button
          appButton="primary"
          type="button"
          size="dialog"
          [busy]="save.busy() ? 'Saving…' : ''"
          [blocked]="save.blocked()"
          (click)="save.run()"
        >
          {{ save.label() }}
        </button>
      </ng-container>
    </app-dialog>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class CarryOverDialog {
  readonly entryId = input.required<string>();

  /** The version that was replaced. */
  readonly fromContentId = input.required<string>();

  readonly facts = input.required<CarryOverFacts>();

  /** The page's way to look again after Undo, when this dialog is gone. */
  readonly undone = input<() => void>();

  readonly carried = output<void>();

  readonly closed = output<void>();

  private readonly api = inject(ApiClient);

  private readonly messages = inject(Messages);

  private readonly undo = inject(LibraryUndo);

  protected readonly intro = computed(() => carryOverIntro(this.facts().kind));

  protected readonly rows = computed(() => carryOverRows(this.facts()));

  protected readonly save = createDialogSave<CarryOver>({
    send: (context) =>
      this.api.post<CarryOver>(
        `/library/items/${this.entryId()}/carry-over`,
        { from_content_id: this.fromContentId() },
        context,
      ),
    what: 'The carry over',
    failedText: 'Nothing was carried over.',
    detail: () => 'Runback couldn’t carry over to the new version.',
    label: 'Carry over',
    saved: (answer) => this.done(answer),
    savedWithoutAnswer: () => {
      this.carried.emit();
      this.closed.emit();
    },
  });

  private done(answer: CarryOver): void {
    const eventId = answer.event_id;

    if (eventId === null) {
      this.messages.note('Nothing was carried over.');
    } else {
      const undone = this.undone();
      // Several things were carried over, so S-5 can't name a single one.
      const words = { failed: 'The undo wasn’t saved.', what: 'what was carried over' };

      this.messages.worked(carriedMessage(carriedFacts(this.facts(), answer)), {
        undo: () => this.undo.run(eventId, words, undone),
      });
    }

    this.carried.emit();
    this.closed.emit();
  }
}
