/**
 * Quick open. Slice D1-I builds it and registers it with `QuickOpen.register`; until then it draws
 * nothing, and Ctrl K goes to the search box.
 */

import { ChangeDetectionStrategy, Component } from '@angular/core';

@Component({
  selector: 'app-quick-open',
  template: '',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class QuickOpenLayer {}
