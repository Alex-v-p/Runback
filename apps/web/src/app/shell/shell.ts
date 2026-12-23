import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  viewChild,
} from '@angular/core';
import { RouterOutlet } from '@angular/router';

import { AppInfo } from '../core/app-info/app-info';
import { ServerStatus } from '../core/server/server-status';

const STATUS_TEXT = {
  checking: 'Checking the server…',
  reachable: 'Server is reachable',
  failing: 'The server has a problem',
  unreachable: 'Server is not reachable',
} as const;

@Component({
  selector: 'app-shell',
  imports: [RouterOutlet],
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
  }

  skipToContent(event: Event): void {
    // With `<base href="/">`, following `#main` would leave the current route.
    event.preventDefault();
    this.main().nativeElement.focus();
  }
}
