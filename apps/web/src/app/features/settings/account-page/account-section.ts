import { ChangeDetectionStrategy, Component, input } from '@angular/core';

import { nextId } from '../../../shared/ui/ids';

/**
 * One part of Account: its name and explanation, beside the controls where both fit (E09) and above
 * them where they don't, also with large text (A9).
 */
@Component({
  selector: 'app-account-section',
  template: `
    <section
      class="flex flex-wrap gap-x-10 gap-y-3 py-4 desktop:border-t desktop:border-line desktop:py-6 wide:py-8"
      [attr.aria-labelledby]="id"
    >
      <div class="grow basis-60">
        <h2 class="m-0 text-section" [id]="id" tabindex="-1">{{ heading() }}</h2>

        @if (about()) {
          <p class="m-0 mt-1 text-control text-muted">{{ about() }}</p>
        }
      </div>

      <div class="min-w-[min(24rem,100%)] grow-999 basis-0">
        <ng-content />
      </div>
    </section>
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AccountSection {
  readonly heading = input.required<string>();

  readonly about = input('');

  protected readonly id = nextId('account-section');
}
