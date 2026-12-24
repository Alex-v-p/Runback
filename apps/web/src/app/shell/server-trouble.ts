import {
  ChangeDetectionStrategy,
  Component,
  booleanAttribute,
  DestroyRef,
  computed,
  inject,
  input,
  signal,
} from '@angular/core';

import { formatClock } from '../core/format/dates';
import { SharedLook } from '../core/refresh/shared-look';
import { ServerStatus } from '../core/server/server-status';
import { Button } from '../shared/ui/button';
import { PageLine } from '../shared/ui/page-line';
import { StatePanel } from '../shared/ui/state-panel';

/**
 * While Runback can't be reached: a line over what was loaded (S-1), or in place of a page that was
 * never loaded.
 */
@Component({
  selector: 'app-server-trouble',
  imports: [Button, PageLine, StatePanel],
  template: `
    @if (whole()) {
      @if (!titled()) {
        <h1 class="sr-only">Runback</h1>
      }

      <app-state-panel icon="offline" heading="Runback can’t be reached" [text]="wholeText()">
        <button appButton type="button" (click)="tryNow()">Try now</button>
      </app-state-panel>
    } @else {
      <app-page-line tone="warn" heading="Runback can’t be reached" [text]="lineText()">
        <button appButton type="button" size="small" (click)="tryNow()">Try now</button>
      </app-page-line>
    }
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ServerTrouble {
  /** Nothing was ever loaded, so there is no old page to show. */
  readonly whole = input(false, { transform: booleanAttribute });

  /** The page has its title elsewhere, in the top bar of the phone. */
  readonly titled = input(false);

  private readonly serverStatus = inject(ServerStatus);

  private readonly sharedLook = inject(SharedLook);

  private readonly now = signal(Date.now());

  private readonly tryingIn = computed(() => {
    const next = this.serverStatus.nextTryAt()?.getTime();
    // The signal only says when to count again: its last tick can be a second old.
    this.now();

    const seconds = next === undefined ? 0 : Math.ceil((next - Date.now()) / 1000);

    if (seconds <= 0) {
      return 'Trying again…';
    }

    return `Trying again in ${seconds} ${seconds === 1 ? 'second' : 'seconds'}.`;
  });

  protected readonly wholeText = computed(
    () => `Check that this device is on your home network or VPN. ${this.tryingIn()}`,
  );

  protected readonly lineText = computed(() => {
    // The age of what is on screen; the last good check only where nothing was loaded.
    const loaded = this.sharedLook.oldestLoadedAt() ?? this.serverStatus.lastReachedAt();
    const since = loaded ? `You’re looking at what was loaded at ${formatClock(loaded)}. ` : '';

    return since + this.tryingIn();
  });

  constructor() {
    const timer = setInterval(() => this.now.set(Date.now()), 1000);

    inject(DestroyRef).onDestroy(() => clearInterval(timer));
  }

  protected tryNow(): void {
    this.serverStatus.tryNow();
  }
}
