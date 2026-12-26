import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';

import { ApiClient } from '../../../core/api/api-client';
import type { components } from '../../../core/api/generated/schema';
import { createLoad } from '../../../core/api/load';
import { WindowSize } from '../../../core/navigation/window-size';
import { Icon } from '../../../shared/ui/icon';
import { PageTitle } from '../../../shared/ui/page-title';
import { PartFailedLine, problemOf } from '../../../shared/ui/part-failed-line';
import { SettingsSide } from '../settings-page/settings-side';
import { timeZoneWords } from '../settings-page/time-zone';
import { AccountSection } from './account-section';
import { ColoursSection } from './colours-section';
import { DevicesSection } from './devices-section';
import { KeyboardSection } from './keyboard-section';
import { PasswordSection } from './password-section';

type AppInfo = components['schemas']['AppInfo'];

/** Account (E09, A9): password, devices, colours, keyboard and messages, date and time. */
@Component({
  selector: 'app-account-page',
  imports: [
    AccountSection,
    ColoursSection,
    DevicesSection,
    Icon,
    KeyboardSection,
    PageTitle,
    PartFailedLine,
    PasswordSection,
    SettingsSide,
  ],
  templateUrl: './account-page.html',
  host: {
    class: 'flex max-w-270 flex-wrap items-start gap-x-12 gap-y-4',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AccountPage {
  private readonly api = inject(ApiClient);

  protected readonly windowSize = inject(WindowSize);

  protected readonly info = createLoad(() => this.api.get<AppInfo>('/app-info'));

  protected readonly infoProblem = computed(() =>
    problemOf('Date and time couldn’t be loaded.', this.info.error()),
  );

  protected readonly timeZone = computed(() => {
    const info = this.info.value();

    return info ? timeZoneWords(info.time_zone) : '';
  });
}
