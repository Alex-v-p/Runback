import { Location } from '@angular/common';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter, withRouterConfig } from '@angular/router';

import { routes } from './app.routes';
import { Address, addresses } from './core/addresses/addresses';

@Component({ template: '' })
class Stub {}

const id = '01930f7e-5a1c-7b42-9d06-2f8e41c7a35b';

const EVERY_PAGE: Address[] = [
  addresses.home(),
  addresses.newRecordings(),
  addresses.games(),
  addresses.noGame(),
  addresses.gameRules(),
  addresses.game(id),
  addresses.playthrough(id, id),
  addresses.organise(id),
  addresses.folders(),
  addresses.folder('recordings'),
  addresses.folder('recordings', '2024/Terraria/Run A'),
  addresses.search(),
  addresses.saved(),
  addresses.checkUp(),
  addresses.watch(id),
  addresses.view(id),
  addresses.activity(),
  addresses.activityEntry(id),
  addresses.settings(),
  addresses.sources(),
  addresses.sources('recordings'),
  addresses.sources('recordings', 'other'),
  addresses.filesThatNeedALook(),
  addresses.account(),
  addresses.backup(),
  addresses.setup(),
  addresses.setup('folders'),
  addresses.setup('check'),
  addresses.setup('demo'),
  addresses.signIn(),
  addresses.passwordReset(),
];

describe('routes', () => {
  it('has a page of its own for every address', async () => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter(
          routes.map((route) => ({
            ...route,
            canActivate: [],
            loadComponent: undefined,
            component: Stub,
          })),
        ),
      ],
    });

    const router = TestBed.inject(Router);

    for (const { commands, queryParams } of EVERY_PAGE) {
      const url = router.createUrlTree(commands, { queryParams });

      await router.navigateByUrl(url);

      const matched = router.routerState.snapshot.root.firstChild?.routeConfig?.path;

      expect(matched, router.serializeUrl(url)).not.toBe('**');
    }
  });

  // What app.config.ts has to set: the default writes the present address over the page before.
  it('keeps the history when a step back is refused', async () => {
    let mayLeave = true;

    TestBed.configureTestingModule({
      providers: [
        provideRouter(
          [
            { path: 'games', component: Stub },
            { path: 'saved', component: Stub },
            { path: 'check-up', component: Stub, canDeactivate: [() => mayLeave] },
          ],
          withRouterConfig({ canceledNavigationResolution: 'computed' }),
        ),
      ],
    });

    const router = TestBed.inject(Router);
    const location = TestBed.inject(Location);
    const settle = () => new Promise((resolve) => setTimeout(resolve, 20));

    router.initialNavigation();
    await router.navigateByUrl('/games');
    await router.navigateByUrl('/saved');
    await router.navigateByUrl('/check-up');

    mayLeave = false;
    location.back();
    await settle();

    expect(location.path()).toBe('/check-up');

    mayLeave = true;
    location.back();
    await settle();

    expect(location.path()).toBe('/saved');
  });
});
