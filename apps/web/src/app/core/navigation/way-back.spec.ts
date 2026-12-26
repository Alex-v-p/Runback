import { Location } from '@angular/common';
import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { PageData } from './page-data';
import { PageHead } from './page-head';
import { NavigationMark, WayBack } from './way-back';

@Component({ template: '' })
class Page {}

const page = (data: Partial<PageData>): PageData => ({
  frame: 'menu',
  width: 'page',
  top: 'back',
  ...data,
});

describe('WayBack', () => {
  let router: Router;
  let wayBack: WayBack;

  beforeEach(async () => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([
          { path: '', component: Page, data: page({ backTo: 'Home' }) },
          { path: 'games', component: Page, data: page({}) },
          {
            path: 'game',
            component: Page,
            data: page({ follows: true, backTo: 'title' }),
          },
          { path: 'watch', component: Page, data: page({ follows: true }) },
          {
            path: 'activity',
            component: Page,
            data: page({ backTo: 'Activity', severalAddresses: '/activity' }),
          },
          {
            path: 'activity/:entryId',
            component: Page,
            data: page({ backTo: 'Activity', severalAddresses: '/activity' }),
          },
        ]),
      ],
    });

    router = TestBed.inject(Router);
    wayBack = TestBed.inject(WayBack);

    // As the app does at its start, so that Back of the browser reaches the router.
    router.setUpLocationChangeListener();
  });

  async function go(url: string, state?: NavigationMark): Promise<string | undefined> {
    await router.navigateByUrl(url, { state: { ...state } });

    return wayBack.line()?.text;
  }

  it('opens no new page for another address of the same one, and leads back from that', async () => {
    await go('/activity');
    await go('/activity/7');

    expect(wayBack.arrival()).toMatchObject({ newPage: false, inPlace: true, spot: null });
    expect(await go('/watch')).toBe('Back to Activity');

    await go('/activity', { mainMenu: true });
    expect(await go('/watch')).toBeUndefined();
  });

  it('keeps naming the starting page while the owner goes on', async () => {
    await go('/');

    expect(await go('/game')).toBe('Back to Home');
    expect(await go('/watch')).toBe('Back to Home');
    expect(await go('/watch?t=5')).toBe('Back to Home');
    expect(await go('/games', { mainMenu: true })).toBeUndefined();
  });

  it('takes the title of the page it started on, and a linked file replaces it', async () => {
    TestBed.inject(PageHead).register(signal({ title: 'Minecraft', inBar: true }));

    await go('/games');
    expect(await go('/game')).toBeUndefined();
    expect(await go('/watch')).toBe('Back to Minecraft');
    expect(await go('/watch?file=2', { linkedFrom: 'x' })).toBe('Back to Minecraft');
  });

  it('brings the earlier line back with the browser, and leads there in one step', async () => {
    await go('/');
    await go('/game');
    await go('/games', { mainMenu: true });

    TestBed.inject(Location).back();
    await new Promise((resolve) => setTimeout(resolve, 20));

    expect(wayBack.line()?.text).toBe('Back to Home');

    wayBack.follow();
    await new Promise((resolve) => setTimeout(resolve, 20));

    expect(router.url).toBe('/');
    expect(wayBack.line()).toBeNull();
  });

  it('knows whether a page of this visit lies before, also after a reload', async () => {
    await go('/');
    expect(wayBack.hasEarlier()).toBe(false);

    await go('/games');
    expect(wayBack.hasEarlier()).toBe(true);
  });

  it('keeps that in the history, which outlives the count of the router', async () => {
    // As after a reload: the entry still has its state, and the router starts counting again.
    TestBed.inject(Location).replaceState('/games', '', { navigationId: 3, depth: 2 });
    router.initialNavigation();
    await new Promise((resolve) => setTimeout(resolve, 20));

    expect(wayBack.hasEarlier()).toBe(true);
  });
});
