import { DOCUMENT, NgComponentOutlet } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  computed,
  effect,
  inject,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { NavigationEnd, NavigationError, Router, RouterOutlet } from '@angular/router';

import { AppInfo } from '../core/app-info/app-info';
import { ERROR_TEXT } from '../core/format/errors';
import { Shortcuts } from '../core/keyboard/shortcuts';
import { focusArrival } from '../core/navigation/focus-arrival';
import { MenuFacts } from '../core/navigation/menu-facts';
import { QuickOpen } from '../core/navigation/quick-open';
import { Selecting } from '../core/navigation/selecting';
import { WayBack } from '../core/navigation/way-back';
import { WindowSize } from '../core/navigation/window-size';
import { ServerStatus } from '../core/server/server-status';
import { SessionState } from '../core/session/session-state';
import { SIGN_IN_AGAIN } from '../core/session/sign-in-again';
import { Overlays } from '../shared/layers/overlays';
import { Button } from '../shared/ui/button';
import { Icon } from '../shared/ui/icon';
import { StatePanel } from '../shared/ui/state-panel';
import { SearchBox } from './search-box';
import { ServerTrouble } from './server-trouble';
import { SideMenu } from './side-menu';
import { Tabs } from './tabs';
import { TopBar } from './top-bar';

const WIDTHS = {
  page: 'max-w-page',
  wide: 'max-w-page-wide',
  full: 'max-w-full',
} as const;

/** The frame around every page: the menu or tabs, the search box and the lines on top. */
@Component({
  selector: 'app-shell',
  imports: [
    Button,
    Icon,
    NgComponentOutlet,
    Overlays,
    RouterOutlet,
    SearchBox,
    ServerTrouble,
    SideMenu,
    StatePanel,
    Tabs,
    TopBar,
  ],
  templateUrl: './shell.html',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Shell {
  private readonly appInfo = inject(AppInfo);

  private readonly serverStatus = inject(ServerStatus);

  private readonly session = inject(SessionState);

  private readonly wayBack = inject(WayBack);

  private readonly menuFacts = inject(MenuFacts);

  private readonly windowSize = inject(WindowSize);

  private readonly document = inject(DOCUMENT);

  protected readonly selecting = inject(Selecting);

  private readonly main = viewChild.required<ElementRef<HTMLElement>>('main');

  private readonly signInAgainDialog = inject(SIGN_IN_AGAIN);

  private readonly failedPage = signal<string | null>(null);

  protected readonly demoMode = this.appInfo.demoMode;

  protected readonly line = this.wayBack.line;

  protected readonly phone = this.windowSize.phone;

  protected readonly data = computed(() => this.wayBack.arrival().data);

  protected readonly framed = computed(() => this.data().frame !== 'bare');

  protected readonly narrowMenu = computed(
    () => this.data().frame === 'narrow' || !this.windowSize.wide(),
  );

  protected readonly hasSearchBox = computed(() => this.data().frame === 'menu' && !this.phone());

  protected readonly width = computed(() => WIDTHS[this.data().width]);

  protected readonly neverReached = computed(
    () => this.serverStatus.isAway() && this.serverStatus.lastReachedAt() === null,
  );

  protected readonly away = this.serverStatus.isAway;

  /** The address of a page whose code couldn't be fetched. */
  protected readonly brokenPage = this.failedPage.asReadonly();

  protected readonly brokenText = ERROR_TEXT.pageFailed;

  protected readonly signInAgain = computed(() =>
    this.framed() && this.session.hadSession() && this.session.signedOut()
      ? this.signInAgainDialog
      : null,
  );

  constructor() {
    const router = inject(Router);
    const shortcuts = inject(Shortcuts);
    const quickOpen = inject(QuickOpen);
    const destroyRef = inject(DestroyRef);

    this.appInfo.load();

    destroyRef.onDestroy(shortcuts.on('/', () => quickOpen.toSearchBox()));
    destroyRef.onDestroy(shortcuts.on('ctrl+k', () => quickOpen.open()));

    router.events.pipe(takeUntilDestroyed()).subscribe((event) => {
      if (event instanceof NavigationError) {
        this.failedPage.set(event.url);
      } else if (event instanceof NavigationEnd) {
        this.failedPage.set(null);
      }
    });

    // A request may have failed while the server was still starting, before or after a good check.
    effect(() => {
      if (this.serverStatus.successfulChecks() > 0) {
        untracked(() => this.appInfo.loadIfMissing());
      }
    });

    effect(() => {
      if (this.framed()) {
        untracked(() => this.menuFacts.start());
      }
    });

    let wasSignedOut = false;

    effect(() => {
      const signedOut = this.session.signedOut();

      if (wasSignedOut && !signedOut) {
        untracked(() => this.menuFacts.reload());
      }

      wasSignedOut = signedOut;
    });

    let stopFocusing = () => {};

    effect(() => {
      const arrival = this.wayBack.arrival();

      stopFocusing();

      // After the new page has drawn its title.
      const later = setTimeout(() => {
        stopFocusing = focusArrival(arrival, this.document);
      });

      stopFocusing = () => clearTimeout(later);
    });

    destroyRef.onDestroy(() => stopFocusing());
  }

  protected skipToContent(event: Event): void {
    // With `<base href="/">`, following `#main` would leave the current route.
    event.preventDefault();
    this.main().nativeElement.focus();
  }

  protected goBack(event: Event): void {
    event.preventDefault();
    this.wayBack.follow();
  }

  protected loadAgain(address: string): void {
    this.document.defaultView?.location.assign(address);
  }
}
