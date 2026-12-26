import { Location } from '@angular/common';
import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { routes } from '../app.routes';
import { apiInterceptors } from '../core/api/interceptors';
import { formatClock } from '../core/format/dates';
import { Shortcuts } from '../core/keyboard/shortcuts';
import { WindowSize } from '../core/navigation/window-size';
import { ServerStatus } from '../core/server/server-status';
import { takeAskedPage } from '../core/session/require-session';
import { SessionState } from '../core/session/session-state';
import { UnsavedChanges } from '../shared/layers/unsaved';
import { Shell } from './shell';

@Component({ template: '<h1>Slow page</h1>' })
class SlowPage {}

describe('Frame', () => {
  /** Ends the wait for the page at /slow. */
  let slowPage: { arrive: () => void; fail: () => void };

  async function open(
    url: string,
    { phone = false, wide = true, session = true, visit = true } = {},
  ) {
    TestBed.configureTestingModule({
      providers: [
        // A page whose code can't be fetched.
        provideRouter([
          // A page whose code is still on its way.
          {
            path: 'slow',
            loadComponent: () =>
              new Promise<typeof SlowPage>((resolve, reject) => {
                slowPage = {
                  arrive: () => resolve(SlowPage),
                  fail: () => reject(new Error('gone')),
                };
              }),
          },
          { path: 'broken', loadComponent: () => Promise.reject(new Error('gone')) },
          {
            path: 'unfetched',
            loadComponent: () => Promise.reject(new Error('gone')),
            data: { frame: 'menu', width: 'page', top: 'back' },
          },
          ...routes,
        ]),
        provideHttpClient(withInterceptors(apiInterceptors)),
        provideHttpClientTesting(),
        {
          provide: WindowSize,
          useValue: { phone: () => phone, wide: () => wide },
        },
      ],
    });

    if (session) {
      TestBed.inject(SessionState).markSignedIn();
    }

    const fixture = TestBed.createComponent(Shell);
    const element = fixture.nativeElement as HTMLElement;

    document.body.append(element);

    const settle = async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
      await fixture.whenStable();
    };
    const go = async (to: string) => {
      const navigation = TestBed.inject(Router).navigateByUrl(to);

      // Without a session the guard asks; here Runback doesn't answer.
      if (!session) {
        // Not `settle`: the app isn't stable while the guard waits.
        await new Promise((resolve) => setTimeout(resolve, 20));
        TestBed.inject(HttpTestingController)
          .match('/api/app-info')
          .filter((request) => !request.cancelled)
          .forEach((request) => request.flush('', { status: 502, statusText: 'Bad Gateway' }));
      }

      await navigation.catch((error: unknown) => {
        if (to !== '/broken' && to !== '/unfetched') {
          throw error;
        }
      });
      await settle();
    };

    if (visit) {
      await go(url);
    }

    // Without those of a hidden page, which nobody sees or hears.
    const titles = () =>
      [...element.querySelectorAll('h1')]
        .filter((h1) => !h1.closest('[hidden]'))
        .map((h1) => h1.textContent?.trim());

    return { element, go, settle, titles };
  }

  it('keeps the menu and the search when the first page cannot be fetched', async () => {
    const { element, settle } = await open('/unfetched');

    await settle();

    expect(element.querySelector('app-side-menu')).not.toBeNull();
    expect(element.querySelector('app-search-box')).not.toBeNull();
    expect(document.activeElement?.textContent).toContain('This page couldn’t be loaded');
  });

  /** Starts for /slow, with a clock that only moves by `pass`. */
  function openSlowPage() {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });

    const opened = TestBed.inject(Router)
      .navigateByUrl('/slow')
      .catch(() => false);
    const pass = async (milliseconds: number) => {
      await vi.advanceTimersByTimeAsync(milliseconds);
      TestBed.tick();
      await vi.advanceTimersByTimeAsync(20);
      TestBed.tick();
    };

    return { opened, pass };
  }

  function buttonNamed(element: HTMLElement, name: string): HTMLButtonElement | undefined {
    return [...element.querySelectorAll<HTMLButtonElement>('main button')].find(
      (button) => button.textContent?.trim() === name,
    );
  }

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('shows the sources and the number of Check-up in the menu', async () => {
    const { element, settle } = await open('/games');
    const server = TestBed.inject(HttpTestingController);

    server.expectOne('/api/sources').flush({
      items: [
        {
          id: '1',
          key: 'recordings',
          display_name: 'Recordings',
          health: 'offline',
          scan: null,
          datasets: [],
        },
      ],
    });
    server.expectOne('/api/check-up?limit=1').flush({ counts: { game: 3, copy: 1 } });
    await settle();

    const menu = element.querySelector('app-side-menu')!;

    expect(menu.querySelector('[aria-label="What is wrong with Recordings"]')).not.toBeNull();
    expect(menu.querySelector('a[href="/check-up"]')?.textContent).toContain('4');
    expect(menu.querySelector('[aria-current="page"]')?.getAttribute('href')).toBe('/games');
  });

  it.each([
    { url: '/', phone: false, narrowPage: false },
    { url: '/', phone: true, narrowPage: false },
    { url: '/saved', phone: true, narrowPage: false },
    { url: '/check-up', phone: true, narrowPage: false },
    { url: '/watch/1', phone: false, narrowPage: true },
    { url: '/sign-in', phone: false, narrowPage: false },
    { url: '/nothing/like/this', phone: false, narrowPage: false },
  ])('has one title at $url, phone: $phone', async ({ url, phone, narrowPage }) => {
    const { element, titles } = await open(url, { phone });

    expect(titles()).toHaveLength(1);

    if (narrowPage) {
      expect(element.querySelector('app-search-box')).toBeNull();
    }
  });

  it('says how old the content is, not when Runback last answered', async () => {
    const loadedAt = new Date('2026-12-23T15:00:00');

    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(loadedAt);

    const { element, settle } = await open('/games');
    const server = TestBed.inject(HttpTestingController);
    const serverStatus = TestBed.inject(ServerStatus);

    server.expectOne('/api/sources').flush({ items: [] });
    vi.setSystemTime(new Date('2026-12-23T15:42:00'));
    server.expectOne('/api/health').flush({ status: 'ok' });
    serverStatus.check();
    server.expectOne('/api/health').error(new ProgressEvent('error'));
    await settle();

    expect(element.querySelector('app-server-trouble')?.textContent).toContain(
      formatClock(loadedAt),
    );

    vi.useRealTimers();
  });

  it('has tabs and a named menu button on the phone', async () => {
    const { element, settle } = await open('/', { phone: true });

    TestBed.inject(HttpTestingController)
      .expectOne('/api/check-up?limit=1')
      .flush({ counts: { game: 4 } });
    await settle();

    expect(element.querySelectorAll('app-tabs a')).toHaveLength(4);
    expect(element.querySelector('[aria-label="Menu, 4 to decide"]')).not.toBeNull();
    expect(element.querySelector('app-side-menu')).toBeNull();
  });

  it('moves the focus to the title of the first page and of the next one', async () => {
    const { go } = await open('/');

    expect(document.activeElement?.tagName).toBe('H1');

    await go('/games');

    expect(document.activeElement?.textContent?.trim()).toBe('Games');
    expect(TestBed.inject(Location).path()).toBe('/games');
  });

  it('goes to Sign in when a visit that never had a session turns out to have none', async () => {
    const { settle } = await open('/saved', { session: false });

    expect(TestBed.inject(Location).path()).toBe('/saved');

    TestBed.inject(SessionState).markSignedOut();
    await settle();
    await settle();

    expect(TestBed.inject(Location).path()).toBe('/sign-in');
    expect(takeAskedPage(document)).toBe('/saved');
  });

  it('stays on the page when a session that was there ends', async () => {
    const { settle } = await open('/saved');

    TestBed.inject(SessionState).markSignedOut();
    await settle();

    expect(TestBed.inject(Location).path()).toBe('/saved');
  });

  it.each([
    { url: '/sign-in', signedIn: true },
    { url: '/games', signedIn: false },
  ])('has no keys at $url, signed in: $signedIn', async ({ url, signedIn }) => {
    const { settle } = await open(url);

    if (!signedIn) {
      TestBed.inject(SessionState).markSignedOut();
      await settle();
    }

    for (const init of [{ key: 'k', ctrlKey: true }, { key: '?' }]) {
      document.dispatchEvent(new KeyboardEvent('keydown', { ...init, cancelable: true }));
      await settle();
    }

    expect(TestBed.inject(Location).path()).toBe(url);
    expect(TestBed.inject(Shortcuts).listOpen()).toBe(false);
  });

  it('shows the page again when the owner chooses it after another one failed', async () => {
    const { element, go, settle } = await open('/');
    const router = TestBed.inject(Router);

    await router.navigateByUrl('/broken').catch(() => undefined);
    await settle();

    expect(element.querySelector<HTMLElement>('main > div')!.hidden).toBe(true);

    await go('/');

    expect(element.querySelector<HTMLElement>('main > div')!.hidden).toBe(false);
  });

  it('leads back to the page under one that failed, with its button or Back on the phone', async () => {
    const { element, settle } = await open('/', { phone: true });
    const router = TestBed.inject(Router);
    const page = element.querySelector<HTMLElement>('main > div')!;
    const fail = async () => {
      await router.navigateByUrl('/broken').catch(() => undefined);
      await settle();
      expect(page.hidden).toBe(true);
    };

    await fail();
    [...element.querySelectorAll('main button')]
      .find((button) => button.textContent?.trim() === 'Go back')!
      .dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
    await settle();

    expect(page.hidden).toBe(false);
    expect(document.activeElement?.tagName).toBe('H1');

    await fail();
    history.back();
    await settle();
    await settle();

    expect(page.hidden).toBe(false);
    expect(router.url).toBe('/');
  });

  it.each(['/broken', '/sign-in'])(
    'offers no way back from a failed page without an earlier one, opened at %s',
    async (first) => {
      const { element, go } = await open(first);

      await go('/broken');

      const buttons = [...element.querySelectorAll('main button')].map((button) =>
        button.textContent?.trim(),
      );

      expect(buttons).toContain('Try again');
      expect(buttons).not.toContain('Go back');
    },
  );

  it('goes to Sign in again after signing out, Back and no answer', async () => {
    const { go, settle } = await open('/saved');
    const session = TestBed.inject(SessionState);

    session.end();
    await go('/sign-in');
    void TestBed.inject(Router).navigateByUrl('/saved');
    await new Promise((resolve) => setTimeout(resolve, 20));
    TestBed.inject(HttpTestingController)
      .match('/api/app-info')
      .filter((request) => !request.cancelled)
      .forEach((request) => request.flush('', { status: 502, statusText: 'Bad Gateway' }));
    await settle();
    await settle();

    expect(TestBed.inject(Location).path()).toBe('/sign-in');
  });

  it('asks for the mode of the library again after signing in', async () => {
    const { settle } = await open('/sign-in');
    const server = TestBed.inject(HttpTestingController);

    server
      .match('/api/app-info')
      .forEach((request) => request.flush({}, { status: 401, statusText: 'x' }));
    // Why it ended is asked before anything else happens.
    server.match('/api/auth/status').forEach((request) => request.flush({}));
    await settle();

    TestBed.inject(SessionState).markSignedIn();
    await settle();

    server.expectOne('/api/app-info');
  });

  it.each([false, true])(
    'stands in for a page whose code is on its way, phone: %s',
    async (phone) => {
      const { element, titles } = await open('/games', { phone });
      const page = element.querySelector<HTMLElement>('[data-page]')!;
      const { pass } = openSlowPage();

      await pass(200);
      expect(page.hidden).toBe(false);

      await pass(200);
      expect(page.hidden).toBe(true);
      expect(element.querySelector('app-shapes')).not.toBeNull();
      expect(titles()).toEqual(['Runback']);

      await pass(10_000);
      expect(element.querySelector('main button')?.textContent).toContain('Try again');

      await pass(50_000);
      expect(titles()).toEqual(['This page couldn’t be loaded']);
    },
  );

  it('still opens a page that arrives after the error', async () => {
    const { titles } = await open('/games');
    const { pass } = openSlowPage();

    await pass(60_000);
    slowPage.arrive();
    await pass(0);

    expect(titles()).toEqual(['Slow page']);
  });

  it.each(['arrive', 'fail'] as const)(
    'keeps the page that the owner went back to when the other one does %s later',
    async (ending) => {
      const { element, titles } = await open('/games');
      const { opened, pass } = openSlowPage();

      await pass(60_000);
      buttonNamed(element, 'Go back')!.click();
      await pass(0);
      slowPage[ending]();
      await pass(0);

      expect(await opened).toBe(false);
      expect(titles()).toEqual(['Games']);
      expect(TestBed.inject(Router).url).toBe('/games');
    },
  );

  it('stays on a page with text that was typed after another page was asked for', async () => {
    const { element, titles } = await open('/games');
    const { opened, pass } = openSlowPage();

    await pass(100);
    TestBed.inject(UnsavedChanges).register(() => ({
      line: 'The name is not saved.',
      discard: () => undefined,
    }));
    element.querySelector('h1')!.dispatchEvent(new Event('input', { bubbles: true }));
    slowPage.arrive();
    await pass(400);

    expect(await opened).toBe(false);
    expect(titles()).toEqual(['Games']);
  });

  it('brings the page back at its height', async () => {
    const { element } = await open('/games');
    const scrollTo = vi.fn();
    const { pass } = openSlowPage();

    vi.stubGlobal('scrollTo', scrollTo);
    vi.stubGlobal('scrollY', 3000);
    await pass(400);

    // What the browser makes of it once the page is hidden.
    vi.stubGlobal('scrollY', 0);
    await pass(60_000);
    expect(scrollTo).not.toHaveBeenCalled();

    buttonNamed(element, 'Go back')!.click();
    await pass(0);

    expect(scrollTo).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ top: 3000 }));
  });

  it('does not show the page in between when another one is chosen instead', async () => {
    const { element, titles } = await open('/games');
    const page = element.querySelector<HTMLElement>('[data-page]')!;
    const { pass } = openSlowPage();

    await pass(400);

    void TestBed.inject(Router).navigateByUrl('/slow?other');
    await pass(100);
    expect(page.hidden).toBe(true);

    await TestBed.inject(Router).navigateByUrl('/games');
    await pass(0);
    expect(page.hidden).toBe(false);
    expect(titles()).toEqual(['Games']);
  });

  it('waits as long as ever for the page after a first one that failed', async () => {
    const { element, titles } = await open('/broken');

    vi.spyOn(performance, 'now').mockReturnValue(120_000);

    const { pass } = openSlowPage();

    await pass(400);
    expect(titles()).toEqual(['Runback']);
    expect(element.querySelector('app-shapes')).not.toBeNull();
    expect(buttonNamed(element, 'Try again')).toBeUndefined();

    await pass(10_000);
    expect(buttonNamed(element, 'Try again')).toBeDefined();
  });

  it('counts the wait for the first page from the start of the visit', async () => {
    const { element } = await open('/games', { visit: false });

    vi.spyOn(performance, 'now').mockReturnValue(9_000);

    const { pass } = openSlowPage();

    await pass(1_100);

    expect(buttonNamed(element, 'Try again')).toBeDefined();
  });

  it('moves the focus to the title of the error from the line that goes', async () => {
    const { element } = await open('/games');
    const { pass } = openSlowPage();

    await pass(10_000);
    buttonNamed(element, 'Try again')!.focus();
    await pass(50_000);

    expect(document.activeElement?.tagName).toBe('H1');
    expect(document.activeElement?.textContent).toContain('This page couldn’t be loaded');
  });

  it('reads the error out when the focus is somewhere else', async () => {
    const { element } = await open('/games');
    const link = element.querySelector<HTMLElement>('app-side-menu a[href="/saved"]')!;
    const { pass } = openSlowPage();

    link.focus();
    await pass(60_000);

    expect(document.activeElement).toBe(link);
    expect(element.querySelector('app-message-outlet [role="alert"]')?.textContent).toContain(
      'This page couldn’t be loaded',
    );
  });

  it.each(['the arrow', 'Back'])('leads from the grey shapes to the page with %s', async (way) => {
    const { element, titles } = await open('/activity', { phone: true });
    const { pass } = openSlowPage();

    await pass(400);
    expect(titles()).toEqual(['Runback']);

    if (way === 'Back') {
      history.back();
      // The step of the browser takes real time.
      vi.useRealTimers();
      await new Promise((resolve) => setTimeout(resolve, 50));
      TestBed.tick();
    } else {
      element.querySelector<HTMLButtonElement>('app-top-bar [aria-label="Back"]')!.click();
      await pass(0);
    }

    expect(titles()).toEqual(['Activity']);
    expect(TestBed.inject(Router).url).toBe('/activity');
    expect(TestBed.inject(Router).currentNavigation()).toBeNull();
  });

  it('has one title when another page fails to load', async () => {
    const { element, settle, titles } = await open('/settings', { phone: true });

    await TestBed.inject(Router)
      .navigateByUrl('/broken')
      .catch(() => undefined);
    await settle();

    expect(titles()).toEqual(['This page couldn’t be loaded']);
  });

  it('keeps one title while Runback was never reached', async () => {
    const { element, settle, titles } = await open('/activity', { phone: true });

    TestBed.inject(HttpTestingController)
      .expectOne('/api/health')
      .error(new ProgressEvent('error'));
    await settle();

    // The page itself is hidden, so only the top bar says a title.
    expect(titles()).toEqual(['Activity']);
    expect(element.querySelector('app-server-trouble')).not.toBeNull();
  });

  it('has one title when Runback was never reached and another page fails', async () => {
    const { settle, titles } = await open('/activity', { phone: true });

    TestBed.inject(HttpTestingController)
      .expectOne('/api/health')
      .error(new ProgressEvent('error'));
    await TestBed.inject(Router)
      .navigateByUrl('/broken')
      .catch(() => undefined);
    await settle();

    expect(titles()).toEqual(['Runback']);
  });

  it('moves the focus to the title when Try now brings Runback back', async () => {
    const { element, settle } = await open('/games');
    const server = TestBed.inject(HttpTestingController);

    server.expectOne('/api/health').error(new ProgressEvent('error'));
    await settle();

    const tryNow = element.querySelector<HTMLButtonElement>('app-server-trouble button')!;

    tryNow.focus();
    tryNow.click();
    server.expectOne('/api/health').flush({ status: 'ok' });
    await settle();
    await settle();

    expect(element.querySelector('app-server-trouble')).toBeNull();
    expect(document.activeElement?.tagName).toBe('H1');
  });

  it('opens the menu of the phone as a dialog and says so on its button', async () => {
    const { element, settle } = await open('/', { phone: true });
    const button = element.querySelector<HTMLButtonElement>('[aria-label^="Menu"]')!;

    expect(button.getAttribute('aria-expanded')).toBe('false');

    button.click();
    await settle();

    const sheet = element.querySelector('dialog[aria-label="Menu"]')!;

    expect(sheet.hasAttribute('open')).toBe(true);
    expect(sheet.querySelector('[role="menu"]')).not.toBeNull();
    expect(button.getAttribute('aria-expanded')).toBe('true');

    document.activeElement!.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }),
    );
    await settle();

    expect(element.querySelector('dialog[aria-label="Menu"]')).toBeNull();
    expect(button.getAttribute('aria-expanded')).toBe('false');
    expect(document.activeElement).toBe(button);
  });

  it('puts the cursor in the search box with "/"', async () => {
    const { element } = await open('/');

    document.dispatchEvent(new KeyboardEvent('keydown', { key: '/', cancelable: true }));

    expect(document.activeElement).toBe(element.querySelector('[data-search-box]'));
  });
});
