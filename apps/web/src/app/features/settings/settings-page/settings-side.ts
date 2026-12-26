import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import { addresses } from '../../../core/addresses/addresses';

export type SettingsPageName = 'sources' | 'account';

/**
 * The list beside every settings page but the list itself (A2b). Not on the phone, where the back
 * arrow leads to the list.
 */
@Component({
  selector: 'app-settings-side',
  imports: [RouterLink],
  template: `
    <nav class="flex flex-col gap-1" aria-label="Settings">
      <a
        class="mb-3 flex min-h-11 items-center rounded-control px-3 text-section text-text no-underline"
        [routerLink]="settings"
      >
        Settings
      </a>

      @for (link of links; track link.name) {
        <a
          class="flex min-h-11 items-center rounded-control border px-3 text-action no-underline"
          [class]="
            link.name === current()
              ? 'border-edge bg-raised text-text'
              : 'border-transparent text-muted'
          "
          [routerLink]="link.commands"
          [attr.aria-current]="link.name === current() ? 'page' : null"
        >
          {{ link.words }}
        </a>
      }
    </nav>
  `,
  host: { class: 'hidden desktop:block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SettingsSide {
  readonly current = input.required<SettingsPageName>();

  protected readonly settings = addresses.settings().commands;

  protected readonly links: { name: SettingsPageName; words: string; commands: string[] }[] = [
    { name: 'sources', words: 'Sources', commands: addresses.sources().commands },
    { name: 'account', words: 'Account', commands: addresses.account().commands },
  ];
}
