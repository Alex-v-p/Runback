import { Location } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  booleanAttribute,
  computed,
  inject,
  input,
  linkedSignal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { Address, addresses } from '../../../core/addresses/addresses';
import { ApiClient } from '../../../core/api/api-client';
import type { components } from '../../../core/api/generated/schema';
import { createLoad } from '../../../core/api/load';
import { Icon } from '../../../shared/ui/icon';
import { PageTitle } from '../../../shared/ui/page-title';
import { PartFailedLine, problemOf } from '../../../shared/ui/part-failed-line';
import { BackupLine } from '../backup-line/backup-line';
import { Source, sourcesSummary } from './sources-summary';
import { timeZoneWords } from './time-zone';

type AppInfo = components['schemas']['AppInfo'];

/** The list of Settings (A8, A9): Sources, Account, Backup and About. */
@Component({
  selector: 'app-settings-list',
  imports: [BackupLine, Icon, PageTitle, PartFailedLine, RouterLink],
  templateUrl: './settings-list.html',
  host: { class: 'block max-w-190' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SettingsList {
  /** How the address `/settings/backup` opens the page. */
  readonly backupOpen = input(false, { transform: booleanAttribute });

  private readonly api = inject(ApiClient);

  private readonly location = inject(Location);

  protected readonly info = createLoad(() => this.api.get<AppInfo>('/app-info'));

  protected readonly sources = createLoad(() => this.api.get<{ items: Source[] }>('/sources'));

  protected readonly sourcesAddress: Address = addresses.sources();

  protected readonly accountAddress: Address = addresses.account();

  protected readonly demo = computed(() => this.info.value()?.mode === 'demo');

  protected readonly summary = computed(() => {
    const sources = this.sources.value();

    if (!sources) {
      return null;
    }

    return sourcesSummary(sources.items, this.info.value() ? this.demo() : null);
  });

  protected readonly summaryFailed = computed(
    () =>
      this.summary() === null &&
      (this.sources.phase() === 'failed' || this.info.phase() === 'failed'),
  );

  protected readonly about = computed(() => {
    const info = this.info.value();

    return [
      { name: 'Runback version', value: info?.version },
      {
        name: 'Library',
        value: info && (info.mode === 'demo' ? 'Demo library' : 'Your own recordings'),
      },
      { name: 'Days and times', value: info && timeZoneWords(info.time_zone) },
    ];
  });

  protected readonly aboutProblem = computed(() =>
    problemOf('These details couldn’t be loaded.', this.info.error()),
  );

  protected readonly open = linkedSignal(() => this.backupOpen());

  protected setBackupOpen(open: boolean): void {
    this.open.set(open);

    // Only the address follows: the page stays, and Back has no step for it.
    const address = open ? addresses.backup() : addresses.settings();

    const path = address.commands.join('/').replace('//', '/');

    // With its state: the frame keeps the way back there.
    this.location.replaceState(path, '', this.location.getState());
  }

  protected retryAbout(): void {
    this.info.reload();
  }
}
