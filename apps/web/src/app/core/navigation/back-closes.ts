import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, Injector, inject, untracked } from '@angular/core';
import { Router } from '@angular/router';

import { WindowSize } from './window-size';

/** What the back button does to the layer on top: `false` when the layer stays open. */
export type BackPress = () => boolean;

export interface BackHandle {
  /** Call when the layer closes by any other way. Navigating right after it is safe. */
  release(): void;
}

interface Layer {
  back: BackPress;
  /** Opened while the router worked on a step of the browser, so without an entry. */
  duringStep: boolean;
}

/** On the way back to the page on screen, after the owner didn't want to leave it. */
interface Return {
  /** The router's number of that page. */
  page: number | undefined;
  direction: number;
}

/** What an entry of the browser's history says about layers. */
interface Marks {
  /** The same for all entries of one page; missing while no layer was opened on it. */
  page: string | undefined;
  /** 0 is the page itself, 1 and up are the entries for its layers. */
  depth: number;
}

interface KeptPage {
  state: object;
  url: string;
}

const STORAGE_PREFIX = 'runback.page.';

const NOTHING_TO_UNDO: BackHandle = { release: () => undefined };

/**
 * On the phone the back button closes a sheet or a dialog (board S06). For that, the page has an
 * extra entry in the browser's history for each open layer, with the same address.
 *
 * A layer that closes in another way leaves its entry: stepping back takes time, and would undo a
 * navigation or remove the entry of the next layer. The spare entry is used again by the next
 * layer, replaced by the next page, or passed over when the owner goes back.
 *
 * Back can also be refused, when the owner keeps editing. The browser then stands on the earlier page
 * already, and the router asks to step to the page on screen. A new entry would cut that page off,
 * so a question that is asked meanwhile gets none.
 *
 * `PageLocation` sends the router's own changes of the history through here, and keeps the steps
 * between entries of one page from the router.
 */
@Injectable({ providedIn: 'root' })
export class BackCloses {
  private readonly view = inject(DOCUMENT).defaultView;

  private readonly windowSize = inject(WindowSize);

  private readonly injector = inject(Injector);

  private layers: Layer[] = [];

  /** The entry on screen, to know after a step where it came from. */
  private here = this.marks();

  private returning: Return | null = null;

  private readonly ownSteps = new WeakSet<object>();

  constructor() {
    const popped = (event: Event) => this.onPop(event);

    this.view?.addEventListener('popstate', popped);
    inject(DestroyRef).onDestroy(() => this.view?.removeEventListener('popstate', popped));
  }

  register(back: BackPress): BackHandle {
    if (!this.windowSize.phone() || !this.view) {
      return NOTHING_TO_UNDO;
    }

    const layer = { back, duringStep: this.isRouterStepping() };

    this.layers.push(layer);

    if (!layer.duringStep) {
      this.addEntries();
    }

    return { release: () => this.remove(layer) };
  }

  /** Whether this step of the browser only concerned layers, so the page stays. */
  isOwnStep(event: object): boolean {
    return this.ownSteps.has(event);
  }

  /** The router opens a page, or the same page with other filters. */
  pushPage(state: unknown, url: string): void {
    const { history, location } = this.view!;
    const pathBefore = location.pathname;
    const pageState = withMarks(state, { page: undefined, depth: 0 });

    if (this.marks().depth > 0) {
      history.replaceState(pageState, '', url);
    } else {
      history.pushState(pageState, '', url);
    }

    this.here = this.marks();

    // A sheet with filters stays open while they change the address.
    if (location.pathname === pathBefore) {
      this.addEntries();
    }
  }

  /** The router, or a part that keeps something with the page, changes the entry on screen. */
  replacePage(state: unknown, url: string): void {
    this.view!.history.replaceState(withMarks(state, this.marks()), '', url);
    this.keepPage();
  }

  /** The router refused a step of the browser and wants the page on screen back. */
  returnToPage(steps: number): void {
    const { history } = this.view!;
    const from = pageNumber(history.state);

    this.returning = {
      page: from === undefined ? undefined : from + steps,
      direction: Math.sign(steps),
    };
    history.go(steps);
  }

  private remove(layer: Layer): void {
    this.layers = this.layers.filter((each) => each !== layer);
  }

  /** Makes sure that every open layer has an entry. */
  private addEntries(): void {
    const { history } = this.view!;
    const page = this.marks().page ?? newPageName();

    let { depth } = this.marks();

    if (depth >= this.layers.length) {
      return;
    }

    history.replaceState(withMarks(history.state, { page, depth }), '');

    while (depth < this.layers.length) {
      depth += 1;
      history.pushState(withMarks(history.state, { page, depth }), '');
    }

    this.here = { page, depth };
    this.keepPage();
  }

  private onPop(event: Event): void {
    const before = this.here;
    const now = this.marks();

    this.here = now;
    this.refreshEntry(now);

    if (this.returning) {
      this.ownSteps.add(event);
      this.continueReturn(this.returning);

      return;
    }

    const top = this.layers.at(-1);

    if (top?.duringStep && this.isRouterStepping()) {
      this.ownSteps.add(event);
      this.closeDuringStep(top);

      return;
    }

    // Another page: the router's work.
    if (now.page === undefined || now.page !== before.page) {
      return;
    }

    this.ownSteps.add(event);

    if (now.depth >= before.depth) {
      return;
    }

    if (!top) {
      // Only spare entries were left, so the owner means the page before this one.
      this.view!.history.go(-(now.depth + 1));

      return;
    }

    if (top.back()) {
      this.remove(top);
    }

    this.addEntries();
  }

  /** The router counts pages, so spare entries between them take more steps. */
  private continueReturn({ page, direction }: Return): void {
    const { history } = this.view!;

    if (page !== undefined && pageNumber(history.state) !== page) {
      history.go(direction);

      return;
    }

    this.returning = null;
    this.addEntries();
  }

  /** Back while the router still works on the Back before it: only the layer closes. */
  private closeDuringStep(top: Layer): void {
    if (top.back()) {
      this.remove(top);
    }

    // A question answered with "Keep editing" makes the router return by itself, before this.
    setTimeout(() => {
      if (!this.returning && this.isRouterStepping()) {
        this.returnToPage(1);
      }
    });
  }

  private isRouterStepping(): boolean {
    // Not a field: the router needs the location, which needs this service.
    const navigation = untracked(this.injector.get(Router).currentNavigation);

    return navigation?.trigger === 'popstate';
  }

  /**
   * Only the entry on screen can be changed, so those under it miss what the page kept since, such
   * as filters in the address and the scroll height. They get it when they come on screen.
   */
  private refreshEntry(marks: Marks): void {
    const kept = marks.page && this.readPage(marks.page);

    if (kept) {
      this.view!.history.replaceState(withMarks(kept.state, marks), '', kept.url);
    }
  }

  // In the storage of the tab, as the history also outlives a reload.
  private keepPage(): void {
    const { page } = this.marks();

    if (page === undefined) {
      return;
    }

    const { history, location, sessionStorage } = this.view!;
    const kept: KeptPage = { state: history.state, url: location.href };

    try {
      sessionStorage.setItem(STORAGE_PREFIX + page, JSON.stringify(kept));
    } catch {
      // Without storage the entry keeps what it had when the layer opened.
    }
  }

  private readPage(page: string): KeptPage | null {
    try {
      const text = this.view!.sessionStorage.getItem(STORAGE_PREFIX + page);

      return text ? (JSON.parse(text) as KeptPage) : null;
    } catch {
      return null;
    }
  }

  private marks(): Marks {
    const state = this.view?.history.state;

    return { page: state?.runbackPage, depth: state?.runbackLayer ?? 0 };
  }
}

function withMarks(state: unknown, { page, depth }: Marks): object {
  const marked: Record<string, unknown> = { ...(state as object | null) };

  delete marked['runbackPage'];
  delete marked['runbackLayer'];

  if (page !== undefined) {
    marked['runbackPage'] = page;
  }

  if (depth > 0) {
    marked['runbackLayer'] = depth;
  }

  return marked;
}

/** The router keeps it in the history for `canceledNavigationResolution: 'computed'`. */
function pageNumber(state: { ɵrouterPageId?: number } | null): number | undefined {
  return state?.ɵrouterPageId;
}

/** Also different from the names before a reload. */
function newPageName(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}
