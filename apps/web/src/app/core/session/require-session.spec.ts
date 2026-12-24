import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { ApiClient } from '../api/api-client';
import { apiInterceptors } from '../api/interceptors';
import { requireSession, takeAskedPage } from './require-session';
import { SessionState } from './session-state';

@Component({ template: '' })
class Page {}

describe('requireSession', () => {
  let router: Router;
  let server: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([
          { path: 'saved', component: Page, canActivate: [requireSession] },
          { path: 'games', component: Page, canActivate: [requireSession] },
          { path: 'sign-in', component: Page },
        ]),
        provideHttpClient(withInterceptors(apiInterceptors)),
        provideHttpClientTesting(),
      ],
    });

    router = TestBed.inject(Router);
    server = TestBed.inject(HttpTestingController);
  });

  async function open(url: string, status: number): Promise<string> {
    const navigation = router.navigateByUrl(url);

    await new Promise((resolve) => setTimeout(resolve));
    server.expectOne('/api/app-info').flush({}, { status, statusText: String(status) });
    await navigation;
    await new Promise((resolve) => setTimeout(resolve));

    return router.url;
  }

  it('goes to Sign in without a session and remembers the page that was asked for', async () => {
    expect(await open('/saved?tab=searches', 401)).toBe('/sign-in');
    expect(takeAskedPage(document)).toBe('/saved?tab=searches');
    expect(takeAskedPage(document)).toBe('/');
  });

  it('opens the page when there is no answer', async () => {
    expect(await open('/saved', 502)).toBe('/saved');
  });

  it('knows of the session from any answer of app-info', async () => {
    const session = TestBed.inject(SessionState);

    await open('/saved', 502);

    expect(session.hadSession()).toBe(false);

    TestBed.inject(ApiClient).get('/app-info').subscribe();
    server.expectOne('/api/app-info').flush({ mode: 'real' });

    expect(session.hadSession()).toBe(true);
  });

  it('stays on the page when the session ends later', async () => {
    await open('/saved', 200);
    TestBed.inject(SessionState).markSignedOut();

    await router.navigateByUrl('/games');

    expect(router.url).toBe('/games');
  });
});
