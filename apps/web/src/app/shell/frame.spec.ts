import { Location } from '@angular/common';
import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { routes } from '../app.routes';
import { apiInterceptors } from '../core/api/interceptors';
import { WindowSize } from '../core/navigation/window-size';
import { SessionState } from '../core/session/session-state';
import { Shell } from './shell';

describe('Frame', () => {
  async function open(url: string, { phone = false, wide = true } = {}) {
    TestBed.configureTestingModule({
      providers: [
        provideRouter(routes),
        provideHttpClient(withInterceptors(apiInterceptors)),
        provideHttpClientTesting(),
        {
          provide: WindowSize,
          useValue: { phone: () => phone, wide: () => wide },
        },
      ],
    });

    TestBed.inject(SessionState).markSignedIn();

    const fixture = TestBed.createComponent(Shell);
    const element = fixture.nativeElement as HTMLElement;

    document.body.append(element);

    const settle = async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
      await fixture.whenStable();
    };
    const go = async (to: string) => {
      await TestBed.inject(Router).navigateByUrl(to);
      await settle();
    };

    await go(url);

    const titles = () => [...element.querySelectorAll('h1')].map((h1) => h1.textContent?.trim());

    return { element, go, settle, titles };
  }

  afterEach(() => (document.body.innerHTML = ''));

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

  it('moves the focus to the title of the next page, not on the first one', async () => {
    const { go } = await open('/');

    expect(document.activeElement).toBe(document.body);

    await go('/games');

    expect(document.activeElement?.textContent?.trim()).toBe('Games');
    expect(TestBed.inject(Location).path()).toBe('/games');
  });

  it('puts the cursor in the search box with "/"', async () => {
    const { element } = await open('/');

    document.dispatchEvent(new KeyboardEvent('keydown', { key: '/', cancelable: true }));

    expect(document.activeElement).toBe(element.querySelector('[data-search-box]'));
  });
});
