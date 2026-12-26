import { DOCUMENT } from '@angular/common';
import {
  DestroyRef,
  Injectable,
  Injector,
  afterNextRender,
  computed,
  effect,
  inject,
  signal,
  untracked,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import {
  Event as RouterEvent,
  GuardsCheckEnd,
  NavigationCancel,
  NavigationCancellationCode,
  NavigationEnd,
  NavigationError,
  NavigationSkipped,
  NavigationStart,
  Router,
} from '@angular/router';

import { UnsavedChanges } from '../../shared/layers/unsaved';
import { GIVE_UP_AFTER_MS, LoadPhase, SHAPES_AFTER_MS, SLOW_AFTER_MS } from '../api/load';
import { PageData, isSamePage, pageData } from './page-data';
import { WindowSize } from './window-size';

/** A page that was asked for and isn't there: still on its way, or failed. */
interface Opening {
  /** The router's number of the navigation. */
  id: number;
  address: string;
  /** Since when the owner waits, on the clock of `performance.now()`. */
  since: number;
  phase: Exclude<LoadPhase, 'ready'>;
}

/**
 * The page the router is on its way to: its code, or the answer about the session. After 0.3
 * seconds something else stands in place of the page on screen, which stays underneath until the
 * other one arrives. After 60 seconds that is the error, but a page that is only slow still opens,
 * unless the owner went back to the page underneath.
 */
@Injectable({ providedIn: 'root' })
export class PageOpening {
  private readonly router = inject(Router);

  private readonly unsaved = inject(UnsavedChanges);

  private readonly document = inject(DOCUMENT);

  private readonly view = this.document.defaultView;

  private readonly injector = inject(Injector);

  private readonly windowSize = inject(WindowSize);

  private readonly opening = signal<Opening | null>(null);

  /** The path of the page on screen or underneath. */
  private readonly shownPath = signal(this.router.navigated ? pathOf(this.router.url) : null);

  /** Of the page on screen, for its other addresses. */
  private shownData = this.router.navigated
    ? pageData(this.router.routerState.snapshot.root)
    : null;

  /** As for a load (rule 381); `ready` while no page is asked for. */
  readonly phase = computed<LoadPhase>(() => this.opening()?.phase ?? 'ready');

  /** Tells one try from the next, also when both end the same way. */
  readonly id = computed(() => this.opening()?.id ?? null);

  /** Something else stands in place of the page. */
  readonly covers = computed(() => isCover(this.opening()));

  private readonly asked = signal<PageData | null>(null);

  /**
   * What the page that is asked for says about its frame, once it may be opened. So the menu and
   * the search are there while its code is on the way, and when that fails.
   */
  readonly askedData = this.asked.asReadonly();

  /** The first page of this visit is still to come. */
  readonly first = computed(() => this.shownPath() === null);

  /**
   * Since when the owner waits for the next navigation, where that is earlier than its start. The
   * first page is waited for since the browser asked for Runback (see `boot.js`).
   */
  private waitingSince: number | null = this.router.navigated ? null : 0;

  private timers: ReturnType<typeof setTimeout>[] = [];

  /** Hidden, the page has no height; this is where it was, until it is put back. */
  private heightUnderneath: number | null = null;

  constructor() {
    this.router.events.pipe(takeUntilDestroyed()).subscribe((event) => this.follow(event));

    // While "Leave without saving?" is asked, the page it is about is on screen.
    let isPaused = false;

    effect(() => {
      const isAsking = this.unsaved.question() !== null;

      untracked(() => {
        const opening = this.opening();

        if (isAsking && opening && opening.phase !== 'failed') {
          isPaused = true;
          this.stopTimers();
          this.change({ ...opening, phase: 'waiting' });
        } else if (!isAsking && isPaused) {
          isPaused = false;

          if (opening?.phase === 'waiting') {
            this.wait({ ...opening, since: this.now() });
          }
        }
      });
    });

    // Typed after the guard asked nothing and before the page is covered: the owner stays.
    const typed = () => {
      if (this.opening() && !this.covers() && this.unsaved.hasText()) {
        this.showPageUnderneath();
      }
    };

    this.document.addEventListener('input', typed);

    inject(DestroyRef).onDestroy(() => {
      this.document.removeEventListener('input', typed);
      this.stopTimers();
    });
  }

  /** Try again: opens the address with a new start of the app. */
  reload(): void {
    const opening = this.opening();

    if (!opening || !this.view) {
      return;
    }

    const { history, location } = this.view;
    const asked = new URL(opening.address, this.document.baseURI);
    const isOpen = asked.pathname === location.pathname && asked.search === location.search;

    if (!isOpen) {
      location.assign(opening.address);

      return;
    }

    // An address that differs in its fragment alone, or not at all, would only be scrolled to.
    if (asked.hash !== location.hash) {
      history.replaceState(history.state, '', opening.address);
    }

    location.reload();
  }

  /** The owner no longer waits: the other page doesn't open any more, however late it arrives. */
  showPageUnderneath(): void {
    const opening = this.opening();
    const navigation = this.router.currentNavigation();

    if (opening && navigation?.id === opening.id) {
      navigation.abort();
    }

    this.end();
  }

  /** How far the page is scrolled, also while something else stands in its place. */
  scrollY(): number {
    return this.heightUnderneath ?? this.view?.scrollY ?? 0;
  }

  private follow(event: RouterEvent): void {
    if (event instanceof NavigationStart) {
      this.start(event);
    } else if (event instanceof GuardsCheckEnd) {
      // Not before: without a sign-in there is no menu to show.
      if (event.shouldActivate) {
        this.asked.set(pageData(event.state.root));
      }
    } else if (event instanceof NavigationEnd) {
      this.arrive(pathOf(event.urlAfterRedirects));
    } else if (event instanceof NavigationSkipped) {
      // The owner chose the page that is still on screen.
      this.end();
    } else if (event instanceof NavigationCancel) {
      this.cancel(event);
    } else if (event instanceof NavigationError) {
      this.fail({ id: event.id, address: event.url, since: this.now(), phase: 'failed' });
    }
  }

  private start({ id, url }: NavigationStart): void {
    const before = this.opening();
    const since = this.waitingSince ?? this.now();

    this.waitingSince = null;

    // Other filters, tabs or addresses of the page on screen leave it where it is.
    if (!before && this.isOnScreen(pathOf(url))) {
      return;
    }

    // What stands over the page stays: the page itself in between would look like an answer.
    this.wait({ id, address: url, since, phase: isCover(before) ? 'shapes' : 'waiting' });
  }

  private isOnScreen(path: string): boolean {
    const shown = this.shownPath();

    if (shown === null || !this.shownData) {
      return path === shown;
    }

    return isSamePage(this.shownData, shown, path, untracked(this.windowSize.phone));
  }

  private cancel({ id, code }: NavigationCancel): void {
    const opening = this.opening();

    if (opening?.id !== id) {
      return;
    }

    if (code === NavigationCancellationCode.Redirect) {
      this.waitingSince = opening.since;
    } else if (code !== NavigationCancellationCode.SupersededByNewNavigation) {
      this.end();
    }

    // After these two another navigation follows at once, and decides what stands over the page.
  }

  private wait(opening: Opening): void {
    const waited = this.now() - opening.since;

    this.stopTimers();
    this.change(opening);

    this.after(SHAPES_AFTER_MS - waited, () => this.change({ ...opening, phase: 'shapes' }));
    this.after(SLOW_AFTER_MS - waited, () => this.change({ ...opening, phase: 'slow' }));
    this.after(GIVE_UP_AFTER_MS - waited, () => this.fail({ ...opening, phase: 'failed' }));
  }

  private fail(opening: Opening): void {
    this.stopTimers();
    this.change(opening);
  }

  private arrive(path: string): void {
    // Another page has a height of its own; the same one with other filters comes back to its own.
    if (path !== this.shownPath()) {
      this.heightUnderneath = null;
    }

    this.shownPath.set(path);
    this.shownData = pageData(this.router.routerState.snapshot.root);
    this.end();
  }

  private end(): void {
    this.stopTimers();
    this.change(null);
  }

  private change(next: Opening | null): void {
    // Before the view follows: hidden, the page makes the document short and the browser scrolls up.
    if (isCover(next) && !this.covers()) {
      this.heightUnderneath ??= this.view?.scrollY ?? 0;
    }

    this.opening.set(next);

    if (!isCover(next) && this.heightUnderneath !== null) {
      afterNextRender(() => this.putHeightBack(), { injector: this.injector });
    }
  }

  private putHeightBack(): void {
    if (this.heightUnderneath !== null && !this.covers()) {
      this.view?.scrollTo({ top: this.heightUnderneath, behavior: 'instant' });
      this.heightUnderneath = null;
    }
  }

  private after(milliseconds: number, run: () => void): void {
    if (milliseconds <= 0) {
      run();
    } else {
      this.timers.push(setTimeout(run, milliseconds));
    }
  }

  private stopTimers(): void {
    this.timers.forEach(clearTimeout);
    this.timers = [];
  }

  private now(): number {
    return this.view?.performance.now() ?? 0;
  }
}

function isCover(opening: Opening | null): boolean {
  return opening !== null && opening.phase !== 'waiting';
}

function pathOf(url: string): string {
  return url.split(/[?#]/)[0];
}
