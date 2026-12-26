import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';

import { AccountSettings } from '../../../core/account/account-settings';
import { WindowSize } from '../../../core/navigation/window-size';
import type { ThemeChoice } from '../../../core/theme/theme';
import { Choice, Choices } from '../../../shared/ui/choices';

const CHOICES: Choice[] = [
  { value: 'dark', label: 'Dark' },
  { value: 'light', label: 'Light' },
  { value: 'system', label: 'Follow this device' },
];

/** The halves that each small picture shows. */
const PICTURES: Readonly<Record<string, string[]>> = {
  dark: ['preview-dark'],
  light: ['preview-light'],
  system: ['preview-dark', 'preview-light'],
};

/**
 * Dark, Light or Follow this device: pictures from 768 px, plain choices on the phone. It saves at
 * once; what isn't saved goes back by itself.
 */
@Component({
  selector: 'app-colours-section',
  imports: [Choices],
  template: `
    @if (windowSize.phone()) {
      <app-choices
        label="Colours"
        [choices]="choices"
        [value]="theme()"
        (valueChange)="choose($event)"
      />
    } @else {
      <fieldset
        class="m-0 grid grid-cols-[repeat(auto-fit,minmax(min(9rem,100%),1fr))] gap-3 border-0 p-0"
      >
        <legend class="sr-only">Colours</legend>

        @for (choice of choices; track choice.value) {
          <label
            class="flex cursor-pointer flex-col gap-2.5 rounded-panel border p-3
              has-focus-visible:outline-3 has-focus-visible:outline-offset-2
              has-focus-visible:outline-focus"
            [class]="choice.value === theme() ? 'border-accent bg-accentsoft' : 'border-line'"
          >
            <span class="flex h-16 overflow-hidden rounded-control border border-edge">
              @for (half of pictures[choice.value]; track half) {
                <span class="flex min-w-0 flex-1 gap-1.5 bg-bg p-2" [class]="half">
                  <span class="w-3.5 shrink-0 rounded-length border border-line bg-side"></span>

                  <span class="flex min-w-0 flex-1 flex-col gap-1.5">
                    <span class="flex-1 rounded-length border border-line bg-raised"></span>
                    <span class="h-1 w-3/4 rounded-full bg-text"></span>
                    <span class="h-1 w-1/2 rounded-full bg-muted"></span>
                  </span>
                </span>
              }
            </span>

            <span class="flex items-center gap-2.5 text-action">
              <input
                class="size-5 shrink-0 accent-accent outline-none"
                type="radio"
                name="colours"
                [value]="choice.value"
                [checked]="choice.value === theme()"
                (change)="choose(choice.value)"
              />

              {{ choice.label }}
            </span>
          </label>
        }
      </fieldset>
    }
  `,
  // The pictures show both looks whatever is chosen, so each sets the few tokens it needs itself.
  // They repeat the values of `styles/theme.css`.
  styles: `
    .preview-dark {
      --bg: #111214;
      --side: #16181b;
      --raised: #24272c;
      --line: #2e3238;
      --text: #f1f2f4;
      --muted: #b0b6bf;
    }

    .preview-light {
      --bg: #f6f7f8;
      --side: #eceef0;
      --raised: #ffffff;
      --line: #dadde1;
      --text: #15171a;
      --muted: #4b525c;
    }
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ColoursSection {
  private readonly account = inject(AccountSettings);

  protected readonly windowSize = inject(WindowSize);

  protected readonly choices = CHOICES;

  protected readonly pictures = PICTURES;

  protected readonly theme = computed(() => this.account.values().theme);

  protected choose(value: string): void {
    void this.account.change({ theme: value as ThemeChoice });
  }
}
