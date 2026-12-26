import { ChangeDetectionStrategy, Component } from '@angular/core';

import { SettingsList } from './settings-page/settings-list';

@Component({
  selector: 'app-settings-page',
  imports: [SettingsList],
  template: '<app-settings-list />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Settings {}
