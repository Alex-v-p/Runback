import { ChangeDetectionStrategy, Component, input } from '@angular/core';

/**
 * The dashed mark of a game that is only suggested, with its reason in words. Confirmed and set
 * games have no mark. The answer buttons of a page are projected after it.
 */
@Component({
  selector: 'app-suggested',
  template: `
    <span
      class="rounded-tick border border-dashed border-accent px-1.5 text-small font-semibold text-accent"
    >
      Suggested
    </span>

    @if (reason()) {
      <span class="text-small text-muted">{{ reason() }}</span>
    }

    <ng-content />
  `,
  host: { class: 'flex flex-wrap items-center gap-x-2 gap-y-1' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Suggested {
  /** From `formatSuggestionReason`. */
  readonly reason = input('');
}
