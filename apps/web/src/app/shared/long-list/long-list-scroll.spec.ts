import { BrowserPlatformLocation, PlatformLocation } from '@angular/common';
import { ApplicationRef, Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, RouterOutlet, provideRouter, withInMemoryScrolling } from '@angular/router';
import { Subject } from 'rxjs';

import { PageScroll } from '../../core/navigation/page-scroll';
import { WayBack } from '../../core/navigation/way-back';
import { SharedLook } from '../../core/refresh/shared-look';
import { ServerStatus } from '../../core/server/server-status';
import { ListPart, createLongList } from './long-list';

let answers: Subject<ListPart<string>>[] = [];

let listOnScreen: ListPage['list'];

@Component({ selector: 'app-list-page', template: '' })
class ListPage {
  readonly list = createLongList<string>({
    fetch: () => {
      const answer = new Subject<ListPart<string>>();

      answers.push(answer);

      return answer;
    },
    idOf: (item) => item,
    key: () => 'files',
  });

  constructor() {
    listOnScreen = this.list;
  }
}

@Component({ selector: 'app-other-page', template: '' })
class Page {}

@Component({ imports: [RouterOutlet], template: '<router-outlet />' })
class App {}

/** Enough for a step of the browser, the router's timer and the scrolling after a navigation. */
function settled(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 80));
}

describe('the height of a page with a long list', () => {
  let router: Router;
  let heights: number[];

  const names = (from: number) => Array.from({ length: 60 }, (_, index) => `item ${from + index}`);

  function setScrollY(height: number): void {
    vi.stubGlobal('scrollY', height);
    vi.stubGlobal('pageYOffset', height);
  }

  async function answer(part: ListPart<string>): Promise<void> {
    answers.at(-1)?.next(part);
    await settled();
  }

  async function answerBothParts(): Promise<void> {
    await answer({ items: names(0), next_cursor: 'two' });
    await answer({ items: names(60), next_cursor: null });
  }

  async function start(first: string): Promise<void> {
    router = TestBed.inject(Router);
    TestBed.inject(WayBack);
    TestBed.inject(PageScroll);
    history.pushState(null, '', first);
    TestBed.inject(ApplicationRef).bootstrap(App, document.createElement('div'));
    await settled();
  }

  async function open(url: string): Promise<void> {
    await router.navigateByUrl(url);
    await settled();
  }

  async function pressBack(): Promise<void> {
    history.back();
    await settled();
  }

  /** The list with both parts, scrolled down, then another page. */
  async function leftDeepInTheList(): Promise<void> {
    await start('/list');
    await answer({ items: names(0), next_cursor: 'two' });
    listOnScreen.loadMore();
    await answer({ items: names(60), next_cursor: null });
    setScrollY(900);
    await open('/other');
    heights = [];
  }

  beforeEach(() => {
    answers = [];
    heights = [];
    sessionStorage.clear();
    setScrollY(0);
    vi.stubGlobal('scrollTo', (first: ScrollToOptions | number, top?: number) => {
      const height = typeof first === 'number' ? top! : (first.top ?? 0);

      heights.push(height);
      setScrollY(height);
    });

    TestBed.configureTestingModule({
      providers: [
        { provide: PlatformLocation, useClass: BrowserPlatformLocation },
        { provide: ServerStatus, useValue: { check: vi.fn(), isAway: signal(false) } },
        { provide: SharedLook, useValue: { register: () => () => undefined } },
        provideRouter(
          [
            { path: 'list', component: ListPage },
            { path: 'other', component: Page },
          ],
          withInMemoryScrolling({ scrollPositionRestoration: 'disabled' }),
        ),
      ],
    });
  });

  afterEach(async () => {
    await settled();
    vi.unstubAllGlobals();
  });

  it('comes back after two parts, and only once they are there', async () => {
    await leftDeepInTheList();
    await pressBack();
    await answer({ items: names(0), next_cursor: 'two' });

    expect(heights).toEqual([]);

    await answer({ items: names(60), next_cursor: null });

    expect(heights).toEqual([900]);
  });

  it('keeps that height when the page is left halfway through coming back', async () => {
    await leftDeepInTheList();
    await pressBack();
    await answer({ items: names(0), next_cursor: 'two' });
    setScrollY(100);
    await open('/other');
    heights = [];

    await pressBack();
    await answerBothParts();

    expect(heights).toEqual([900]);
  });

  it('comes back after a reload', async () => {
    sessionStorage.setItem('runback.list.files', JSON.stringify({ count: 120, scrollY: 900 }));
    vi.spyOn(performance, 'getEntriesByType').mockReturnValue([
      { type: 'reload' } as PerformanceNavigationTiming,
    ]);

    await start('/list');
    await answerBothParts();

    expect(heights).toEqual([900]);
  });

  it('leaves a page without a list to the router', async () => {
    await start('/other');
    setScrollY(500);
    await open('/list');
    heights = [];

    await pressBack();

    expect(heights).toEqual([500]);
  });
});
