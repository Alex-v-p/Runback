import { ChangeDetectionStrategy, Component } from '@angular/core';

import { AccountPage } from './account-page/account-page';

@Component({
  selector: 'app-account-route',
  imports: [AccountPage],
  template: '<app-account-page />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Account {}
