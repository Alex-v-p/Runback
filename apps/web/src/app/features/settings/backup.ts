import { ChangeDetectionStrategy, Component } from '@angular/core';

import { SettingsList } from './settings-page/settings-list';

/** `/settings/backup`: the list of settings with Backup open. */
@Component({
  selector: 'app-backup-page',
  imports: [SettingsList],
  template: '<app-settings-list backupOpen />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Backup {}
