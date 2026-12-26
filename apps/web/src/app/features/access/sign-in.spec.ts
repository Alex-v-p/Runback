import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { apiInterceptors } from '../../core/api/interceptors';
import { Messages } from '../../core/messages/messages';
import { ServerStatus } from '../../core/server/server-status';
import { keepAskedPage } from '../../core/session/require-session';
import { SignIn } from './sign-in';

@Component({ template: '' })
class AnyPage {}

describe('SignIn', () => {
  let server: HttpTestingController;

  const status = {
    setup_required: false,
    setup_code: null,
    setup_finished: true,
    demo: false,
    secure_cookies: false,
    session_idle_days: 30,
    session_max_days: 90,
    sign_in_pause_seconds: null,
    signed_out_because: null,
  };

  beforeEach(() => {
    sessionStorage.clear();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([{ path: '**', component: AnyPage }]),
        provideHttpClient(withInterceptors(apiInterceptors)),
        provideHttpClientTesting(),
        { provide: ServerStatus, useValue: { check: vi.fn(), isAway: () => false } },
      ],
    });

    server = TestBed.inject(HttpTestingController);
  });

  async function open(answer: Partial<typeof status>, signedIn: boolean) {
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const navigateByUrl = vi.spyOn(TestBed.inject(Router), 'navigateByUrl').mockResolvedValue(true);
    const fixture = TestBed.createComponent(SignIn);
    const info = server.expectOne('/api/app-info');

    server.expectOne('/api/auth/status').flush({ ...status, ...answer });

    if (signedIn) {
      info.flush({ mode: 'real' });
      server.expectOne('/api/auth/status').flush({ ...status, ...answer });
    } else {
      info.flush({}, { status: 401, statusText: 'x' });
    }

    await fixture.whenStable();

    return { navigate, navigateByUrl };
  }

  it('opens the page that was asked for, with its filters and second', async () => {
    keepAskedPage(document, '/watch/7?at=95');

    const { navigateByUrl } = await open({}, true);

    expect(navigateByUrl).toHaveBeenCalledWith('/watch/7?at=95', { replaceUrl: true });
  });

  it('goes to the folders while setup is not finished', async () => {
    const { navigate } = await open({ setup_finished: false }, true);

    expect(navigate).toHaveBeenCalledWith(['/', 'setup', 'folders'], { replaceUrl: true });
  });

  it('goes to First setup where there is no password yet', async () => {
    const { navigate } = await open({ setup_required: true, setup_finished: false }, false);

    expect(navigate).toHaveBeenCalledWith(['/', 'setup'], { replaceUrl: true });
  });

  it('asks once when a tab comes back, and keeps the asked page until it has opened', async () => {
    keepAskedPage(document, '/watch/7?at=95');

    const navigateByUrl = vi
      .spyOn(TestBed.inject(Router), 'navigateByUrl')
      .mockResolvedValue(false);
    const fixture = TestBed.createComponent(SignIn);

    server.expectOne('/api/auth/status').flush(status);
    server.expectOne('/api/app-info').flush({}, { status: 401, statusText: 'x' });
    await fixture.whenStable();

    window.dispatchEvent(new Event('focus'));
    document.dispatchEvent(new Event('visibilitychange'));
    server.expectOne('/api/app-info').flush({ mode: 'real' });
    server.expectOne('/api/auth/status').flush(status);
    await fixture.whenStable();

    expect(navigateByUrl).toHaveBeenCalledTimes(1);
    expect(sessionStorage.getItem('runback.askedPage')).toBe('/watch/7?at=95');
  });

  it('can be used again when the check after a sign-in fails', async () => {
    const fixture = TestBed.createComponent(SignIn);
    const element = fixture.nativeElement as HTMLElement;

    server.expectOne('/api/auth/status').flush(status);
    server.expectOne('/api/app-info').flush({}, { status: 401, statusText: 'x' });
    await fixture.whenStable();

    const field = element.querySelector<HTMLInputElement>('input[type="password"]')!;

    field.value = 'a made up password';
    field.dispatchEvent(new Event('input'));
    element.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    server.expectOne('/api/health').flush({});
    server.expectOne('/api/auth/sign-in').flush(null);
    server.expectOne('/api/app-info').error(new ProgressEvent('error'));
    await fixture.whenStable();

    expect(element.querySelector('input[type="password"]')!.hasAttribute('readonly')).toBe(false);
    expect(TestBed.inject(Messages).messages()).toHaveLength(1);
  });

  it('shows no form before it knows that this browser is not signed in', async () => {
    const fixture = TestBed.createComponent(SignIn);
    const element = fixture.nativeElement as HTMLElement;

    server.expectOne('/api/auth/status').flush(status);
    await fixture.whenStable();

    expect(element.querySelector('form')).toBeNull();

    server.expectOne('/api/app-info').flush({}, { status: 401, statusText: 'x' });
    await fixture.whenStable();

    expect(element.querySelector('form')).not.toBeNull();
  });
});
