import { BrowserPlatformLocation, LocationStrategy, PlatformLocation } from '@angular/common';
import { ApplicationRef, Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import {
  NavigationStart,
  Router,
  RouterOutlet,
  provideRouter,
  withInMemoryScrolling,
  withRouterConfig,
} from '@angular/router';

import { BackCloses, BackHandle } from './back-closes';
import { PageData } from './page-data';
import { PageLocation } from './page-location';
import { PageScroll } from './page-scroll';
import { WayBack } from './way-back';
import { WindowSize } from './window-size';

@Component({ template: '' })
class Page {}

@Component({ imports: [RouterOutlet], template: '<router-outlet />' })
class App {}

const PAGE: { data: PageData } = { data: { frame: 'menu', width: 'page', top: 'back' } };

/** Enough for a step of the browser, the router's timer and the scrolling after a navigation. */
function settled(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 80));
}

async function pressBack(): Promise<void> {
  history.back();
  await settled();
}

function configure({ phone }: { phone: boolean }): void {
  TestBed.configureTestingModule({
    providers: [{ provide: WindowSize, useValue: { phone: () => phone } }],
  });
}

describe('BackCloses', () => {
  it('closes the layer on top and keeps one that stays open', async () => {
    configure({ phone: true });

    const backCloses = TestBed.inject(BackCloses);
    const closed: string[] = [];
    let mayClose = false;

    backCloses.register(() => {
      closed.push('dialog');

      return mayClose;
    });
    backCloses.register(() => {
      closed.push('menu');

      return true;
    });

    await pressBack();
    await pressBack();

    mayClose = true;
    await pressBack();

    expect(closed).toEqual(['menu', 'dialog', 'dialog']);
  });

  it('leaves the history alone on a desktop', () => {
    configure({ phone: false });

    const length = history.length;

    TestBed.inject(BackCloses)
      .register(() => true)
      .release();

    expect(history.length).toBe(length);
  });
});

describe('BackCloses with the router', () => {
  let router: Router;
  let backCloses: BackCloses;
  let scrolledTo: ReturnType<typeof vi.fn>;
  let loadSlowPage: () => void;
  let answer: (leave: boolean) => void;

  beforeEach(async () => {
    const slowPage = new Promise<typeof Page>((resolve) => {
      loadSlowPage = () => resolve(Page);
    });

    scrolledTo = vi.fn((options: ScrollToOptions) => setScrollY(options.top ?? 0));
    vi.stubGlobal('scrollTo', scrolledTo);
    setScrollY(0);

    configure({ phone: true });
    TestBed.configureTestingModule({
      providers: [
        // The tests of Angular have a history of their own; this one is about the browser's.
        { provide: PlatformLocation, useClass: BrowserPlatformLocation },
        { provide: LocationStrategy, useClass: PageLocation },
        provideRouter(
          [
            { path: 'start', component: Page, ...PAGE },
            { path: 'list', component: Page, ...PAGE },
            { path: 'loaded', component: Page, ...PAGE },
            { path: 'form', component: Page, canDeactivate: [ask], ...PAGE },
            { path: 'slow', loadComponent: () => slowPage, ...PAGE },
          ],
          withInMemoryScrolling({ scrollPositionRestoration: 'disabled' }),
          withRouterConfig({ canceledNavigationResolution: 'computed' }),
        ),
      ],
    });

    router = TestBed.inject(Router);
    backCloses = TestBed.inject(BackCloses);
    TestBed.inject(WayBack);
    TestBed.inject(PageScroll);

    // A real start, which also starts the router's listening and its memory of scroll heights.
    history.pushState(null, '', '/start');
    TestBed.inject(ApplicationRef).bootstrap(App, document.createElement('div'));
    await settled();
    await router.navigateByUrl('/list');
    await settled();
    scrolledTo.mockClear();
  });

  afterEach(async () => {
    await settled();
    vi.unstubAllGlobals();
  });

  function setScrollY(height: number): void {
    vi.stubGlobal('scrollY', height);
    vi.stubGlobal('pageYOffset', height);
  }

  function openLayer(): BackHandle & { closed: boolean } {
    const handle = backCloses.register(() => {
      layer.closed = true;

      return true;
    });
    const layer = { closed: false, release: () => handle.release() };

    return layer;
  }

  /** As the question "Leave without saving?", which is a layer too. */
  function ask(): Promise<boolean> {
    return new Promise((resolve) => {
      answer = (leave) => {
        question.release();
        resolve(leave);
      };

      const question = backCloses.register(() => {
        answer(false);

        return true;
      });
    });
  }

  it('lets a page open that is still loading while a layer closes', async () => {
    openLayer().release();

    const opened = router.navigateByUrl('/slow');

    await settled();
    loadSlowPage();

    expect(await opened).toBe(true);
    expect(router.url).toBe('/slow');
    expect(location.pathname).toBe('/slow');

    await pressBack();
    expect(router.url).toBe('/list');

    await pressBack();
    expect(router.url).toBe('/start');
  });

  it.each(['/slow', '/loaded'])(
    'lets a link out of a sheet open %s when the page removes the sheet meanwhile',
    async (url) => {
      const layer = openLayer();
      const stop = router.events.subscribe((event) => {
        if (event instanceof NavigationStart) {
          queueMicrotask(() => layer.release());
        }
      });
      const opened = router.navigateByUrl(url);

      await settled();
      loadSlowPage();
      await opened;
      stop.unsubscribe();
      await settled();

      expect(location.pathname).toBe(url);

      await pressBack();
      expect(router.url).toBe('/list');
      expect(layer.closed).toBe(false);
    },
  );

  it('closes the second of two layers with Back when it replaced the first', async () => {
    openLayer().release();

    const second = openLayer();

    await settled();
    await pressBack();

    expect(second.closed).toBe(true);
    expect(router.url).toBe('/list');
  });

  it('needs one Back press to leave a page on which two layers closed', async () => {
    const [first, second] = [openLayer(), openLayer()];

    first.release();
    second.release();
    await pressBack();

    expect(router.url).toBe('/start');
  });

  it('stays at its height when a layer closes, with Back or in another way', async () => {
    setScrollY(900);
    openLayer().release();
    await settled();

    openLayer();
    await pressBack();

    expect(scrolledTo).not.toHaveBeenCalled();
  });

  it('comes back to the height of the page after a link out of a sheet', async () => {
    setScrollY(900);

    const layer = openLayer();

    await router.navigateByUrl('/loaded');
    layer.release();
    await settled();
    expect(window.scrollY).toBe(0);

    await pressBack();
    expect(router.url).toBe('/list');
    expect(window.scrollY).toBe(900);
  });

  it('keeps the filters that were set in an open sheet', async () => {
    const sheet = openLayer();

    await router.navigateByUrl('/list?year=2024', { replaceUrl: true });
    await pressBack();

    expect(sheet.closed).toBe(true);
    expect(location.search).toBe('?year=2024');
    expect(router.url).toBe('/list?year=2024');

    await pressBack();
    expect(router.url).toBe('/start');
  });

  it('keeps Back for a sheet that stays open while the address gets other filters', async () => {
    const sheet = openLayer();

    await router.navigateByUrl('/list?year=2024');
    await pressBack();

    expect(sheet.closed).toBe(true);
    expect(router.url).toBe('/list?year=2024');

    await pressBack();
    expect(router.url).toBe('/list');
  });

  it('scrolls to the top for another page, not for other filters', async () => {
    setScrollY(900);
    await router.navigateByUrl('/list?year=2024');
    await settled();
    expect(window.scrollY).toBe(900);

    await router.navigateByUrl('/loaded');
    await settled();
    expect(window.scrollY).toBe(0);
  });

  describe('when Back is refused', () => {
    beforeEach(async () => {
      await router.navigateByUrl('/form');
      await settled();
    });

    async function expectPagesBefore(): Promise<void> {
      await pressBack();
      answer(true);
      await settled();
      expect(router.url).toBe('/list');
      expect(location.pathname).toBe('/list');

      await pressBack();
      expect(router.url).toBe('/start');
    }

    const refusals: [string, () => void | Promise<void>][] = [
      ['Keep editing', () => answer(false)],
      ['another Back', () => pressBack()],
    ];

    it.each(refusals)(
      'keeps the page, its state and the pages before it, by %s',
      async (_, refuse) => {
        const state = history.state;

        await pressBack();
        await refuse();
        await settled();

        expect(router.url).toBe('/form');
        expect(location.pathname).toBe('/form');
        expect(history.state).toEqual(state);

        await expectPagesBefore();
      },
    );

    it('closes an open sheet first, and a sheet that is opened afterwards', async () => {
      const before = openLayer();

      await pressBack();
      expect(before.closed).toBe(true);

      await pressBack();
      answer(false);
      await settled();

      const after = openLayer();

      await pressBack();
      expect(after.closed).toBe(true);
      expect(location.pathname).toBe('/form');

      await expectPagesBefore();
    });

    it('returns over the entries that closed layers left on both pages', async () => {
      await pressBack();
      answer(true);
      await settled();
      openLayer();
      openLayer().release();
      await router.navigateByUrl('/form');
      openLayer().release();

      await pressBack();
      answer(false);
      await settled();

      expect(location.pathname).toBe('/form');
      expect(router.url).toBe('/form');
    });

    it('stays when a link is refused right after a layer closed', async () => {
      openLayer().release();

      const opened = router.navigateByUrl('/loaded');

      await settled();
      answer(false);

      expect(await opened).toBe(false);
      expect(location.pathname).toBe('/form');

      await expectPagesBefore();
    });
  });
});
