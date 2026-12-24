import { DOCUMENT, NgComponentOutlet, NgTemplateOutlet } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  effect,
  inject,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import {
  NavigationEnd,
  NavigationError,
  NavigationSkipped,
  Router,
  RouterOutlet,
} from '@angular/router';

import { addresses } from '../core/addresses/addresses';
import { AppInfo } from '../core/app-info/app-info';
import { ERROR_TEXT } from '../core/format/errors';
import { focusPageTitle, keepFocusIn } from '../core/keyboard/focus';
import { Shortcuts } from '../core/keyboard/shortcuts';
import { ProblemReport } from '../core/messages/report';
import { BackCloses } from '../core/navigation/back-closes';
import { focusArrival } from '../core/navigation/focus-arrival';
import { MenuFacts } from '../core/navigation/menu-facts';
import { PageHead } from '../core/navigation/page-head';
import { createPageOpening } from '../core/navigation/page-opening';
import { QuickOpen } from '../core/navigation/quick-open';
import { Selecting } from '../core/navigation/selecting';
import { WayBack } from '../core/navigation/way-back';
import { WindowSize } from '../core/navigation/window-size';
import { ServerStatus } from '../core/server/server-status';
import { keepAskedPage } from '../core/session/require-session';
import { SessionState } from '../core/session/session-state';
import { SIGN_IN_AGAIN } from '../core/session/sign-in-again';
import { Overlays } from '../shared/layers/overlays';
import { Button } from '../shared/ui/button';
import { Icon } from '../shared/ui/icon';
import { Loading } from '../shared/ui/loading';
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
    Loading,
    NgComponentOutlet,
    NgTemplateOutlet,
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

  private readonly injector = inject(Injector);

  private readonly pageHead = inject(PageHead);

  private readonly problems = inject(ProblemReport);

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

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

  protected readonly brokenText = ERROR_TEXT.pageFailedRest;

  protected readonly opening = createPageOpening((url) => this.failedPage.set(url));

  /** Grey shapes stand in place of the page. */
  protected readonly covering = computed(
    () => !this.neverReached() && ['shapes', 'slow'].includes(this.opening.phase()),
  );

  /** Something else stands in place of the page, so the top bar says nothing about it. */
  protected readonly replaced = computed(() => this.covering() || this.brokenPage() !== null);

  /** A title for the time without any other: before the first page and under grey shapes. */
  protected readonly needsTitle = computed(
    () =>
      this.covering() ||
      (this.opening.first() && !this.neverReached() && this.brokenPage() === null),
  );

  /** The top bar of the phone says the title already. */
  protected readonly titleInBar = computed(
    () => this.framed() && this.phone() && (this.pageHead.heading()?.inBar ?? false),
  );

  /**
   * The page the owner was on, which the panel about the other one covers. There is none when the
   * failed page was opened from a link or in a new tab, also not when Sign in came in between.
   */
  protected readonly hasPageUnderneath = computed(
    () => this.wayBack.arrival().number > 0 && this.framed(),
  );

  protected readonly signInAgain = computed(() =>
    this.framed() && this.session.hadSession() && this.session.signedOut()
      ? this.signInAgainDialog
      : null,
  );

  /** Keys that open pages of the library: only on a framed page, with a session. */
  private readonly keysLive = computed(() => this.framed() && !this.session.signedOut());

  constructor() {
    const router = inject(Router);
    const shortcuts = inject(Shortcuts);
    const quickOpen = inject(QuickOpen);
    const backCloses = inject(BackCloses);
    const destroyRef = inject(DestroyRef);

    this.appInfo.load();

    effect((onCleanup) => {
      if (!this.keysLive()) {
        return;
      }

      const stops = [
        shortcuts.on('/', () => quickOpen.toSearchBox()),
        shortcuts.on('ctrl+k', () => quickOpen.open()),
      ];

      onCleanup(() => stops.forEach((stop) => stop()));
    });

    // "?" is bound by the shortcuts themselves, so its list is closed again.
    effect(() => {
      if (shortcuts.listOpen() && !this.keysLive()) {
        untracked(() => shortcuts.closeList());
      }
    });

    router.events.pipe(takeUntilDestroyed()).subscribe((event) => {
      if (event instanceof NavigationError) {
        this.failedPage.set(event.url);
      } else if (event instanceof NavigationEnd || event instanceof NavigationSkipped) {
        // Skipped: the owner chose the page that is still on screen.
        this.failedPage.set(null);
      }
    });

    // The address is that of the page underneath, so on the phone Back shows that one again.
    effect((onCleanup) => {
      if (this.failedPage() === null || !this.hasPageUnderneath()) {
        return;
      }

      const backHandle = backCloses.register(() => {
        this.showPageUnderneath();

        return true;
      });

      onCleanup(() => backHandle.release());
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

      // The mode of the library needs a session.
      if (wasSignedOut && !signedOut) {
        untracked(() => this.appInfo.load());
      }

      wasSignedOut = signedOut;
    });

    effect(() => {
      if (!this.framed() && this.session.endedByOwner()) {
        untracked(() => this.session.signInShown());
      }
    });

    // Without any session on this visit there is nothing to sign in "again" over: the page was
    // opened while Runback was away, and goes to Sign in like any other.
    effect(() => {
      // Looked at again on every page, also when a navigation was under way the first time.
      this.wayBack.arrival();

      const neverSignedIn =
        this.session.signedOut() && !this.session.hadSession() && !this.session.endedByOwner();

      if (!this.framed() || !neverSignedIn) {
        return;
      }

      untracked(() => {
        // A navigation that is under way asks for the session itself.
        if (!router.currentNavigation()) {
          keepAskedPage(this.document, router.url);
          void router.navigate(addresses.signIn().commands);
        }
      });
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

    // Effects run before the view follows, so what is about to go still has the focus.
    effect(() => {
      if (this.covering()) {
        keepFocusIn(this.focusedWithin('[data-page]') ? this.main().nativeElement : null);
      }
    });

    let wasAway = false;

    effect(() => {
      const away = this.away();

      // The line or panel with "Try now" goes; the focus goes to the title (rule 158).
      if (wasAway && !away && this.focusedWithin('app-server-trouble')) {
        this.focusTitleAfterRender();
      }

      wasAway = away;
    });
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

  protected showPageUnderneath(): void {
    this.failedPage.set(null);
    this.focusTitleAfterRender();
  }

  protected seeDetails(): void {
    this.problems.show({
      sentence: 'Runback couldn’t load this page.',
      when: new Date(),
      reference: null,
    });
  }

  private focusTitleAfterRender(): void {
    afterNextRender(() => focusPageTitle(this.document), { injector: this.injector });
  }

  private focusedWithin(selector: string): boolean {
    const part = this.host.querySelector(selector);

    return part?.contains(this.document.activeElement) ?? false;
  }

  protected loadAgain(address: string): void {
    this.document.defaultView?.location.assign(address);
  }
}
