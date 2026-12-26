import { ChangeDetectionStrategy, Component } from '@angular/core';

/**
 * Runback has no user name. Every password form carries this one, out of sight, so that password
 * managers save the password and find it again.
 */
@Component({
  selector: 'app-owner-name',
  template: `
    <input
      class="sr-only"
      type="text"
      name="username"
      autocomplete="username"
      value="Runback owner"
      readonly
      tabindex="-1"
      aria-hidden="true"
    />
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class OwnerName {}
