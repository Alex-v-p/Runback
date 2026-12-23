import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  effect,
  inject,
  untracked,
  viewChild,
} from '@angular/core';
import { RouterOutlet } from '@angular/router';

import { AppInfo } from '../core/app-info/app-info';
import { ServerStatus } from '../core/server/server-status';
import { Overlays } from '../shared/layers/overlays';

const STATUS_TEXT = {
  checking: 'Checking the server…',
  reachable: 'Server is reachable',
  failing: 'The server has a problem',
  unreachable: 'Server is not reachable',
} as const;

@Component({
  selector: 'app-shell',
  imports: [Overlays, RouterOutlet],
  templateUrl: './shell.html',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Shell {
  private readonly appInfo = inject(AppInfo);
  private readonly serverStatus = inject(ServerStatus);
  private readonly main = viewChild.required<ElementRef<HTMLElement>>('main');

  readonly demoMode = this.appInfo.demoMode;
  readonly reachability = this.serverStatus.reachability;
  readonly statusText = STATUS_TEXT;
  readonly serverHasTrouble = computed(() =>
    ['failing', 'unreachable'].includes(this.reachability()),
  );

  constructor() {
    this.appInfo.load();

    // A request may have failed while the server was still starting, before or after a good check.
    effect(() => {
      if (this.serverStatus.successfulChecks() > 0) {
        untracked(() => this.appInfo.loadIfMissing());
      }
    });
  }

  skipToContent(event: Event): void {
    // With `<base href="/">`, following `#main` would leave the current route.
    event.preventDefault();
    this.main().nativeElement.focus();
  }
}
