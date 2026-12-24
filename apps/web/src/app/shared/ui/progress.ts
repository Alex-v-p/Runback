import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

/**
 * Work that goes on: 6 px over the full width, striped while the share isn't known. Name and action
 * stand above the bar; the second line under it, or above it too with `linesAbove` (Home). Over the
 * picture of the player it is 8 px, 320 px wide at most and centred, with its action below, and the
 * message around it says what it is. It is not read out: only its start, problems and end are.
 */
@Component({
  selector: 'app-progress',
  imports: [NgTemplateOutlet],
  template: `
    <ng-template #action>
      <ng-content />
    </ng-template>

    @if (!overPicture()) {
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="min-w-0">
          <div class="text-body font-semibold">{{ label() }}</div>

          @if (linesAbove() && line()) {
            <div class="text-small text-muted">{{ line() }}</div>
          }
        </div>

        <ng-container [ngTemplateOutlet]="action" />
      </div>
    }

    <div
      class="overflow-hidden rounded-full bg-line"
      [class]="overPicture() ? 'h-2 w-full max-w-80' : 'h-1.5'"
      role="progressbar"
      [attr.aria-label]="label()"
      [attr.aria-valuemin]="percent() === null ? null : 0"
      [attr.aria-valuemax]="percent() === null ? null : 100"
      [attr.aria-valuenow]="percent()"
    >
      @if (percent() === null) {
        <div
          class="h-full bg-[repeating-linear-gradient(90deg,var(--accent)_0_--spacing(6),transparent_--spacing(6)_--spacing(12))]"
        ></div>
      } @else {
        <div class="h-full bg-accent" [style.width.%]="percent()"></div>
      }
    </div>

    @if (overPicture()) {
      <ng-container [ngTemplateOutlet]="action" />
    } @else if (!linesAbove() && line()) {
      <div class="text-small text-muted">{{ line() }}</div>
    }
  `,
  host: {
    class: 'flex flex-col gap-2',
    '[class.items-center]': 'overPicture()',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Progress {
  readonly label = input.required<string>();

  readonly line = input('');

  readonly linesAbove = input(false);

  readonly overPicture = input(false);

  /** From 0 to 1, or null while it isn't known. */
  readonly share = input.required<number | null>();

  protected readonly percent = computed(() => {
    const share = this.share();

    return share === null ? null : Math.round(Math.min(1, Math.max(0, share)) * 100);
  });
}
