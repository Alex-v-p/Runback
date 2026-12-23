import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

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
});
