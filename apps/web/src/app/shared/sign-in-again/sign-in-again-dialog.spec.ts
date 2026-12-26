import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { apiInterceptors } from '../../core/api/interceptors';
import { Messages } from '../../core/messages/messages';
import { ServerStatus } from '../../core/server/server-status';
import { SessionState } from '../../core/session/session-state';
import { SignInAgainDialog } from './sign-in-again-dialog';

describe('SignInAgainDialog', () => {
  let server: HttpTestingController;
  let session: SessionState;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideHttpClient(withInterceptors(apiInterceptors)),
        provideHttpClientTesting(),
        { provide: ServerStatus, useValue: { check: vi.fn(), isAway: () => false } },
      ],
    });

    server = TestBed.inject(HttpTestingController);
    session = TestBed.inject(SessionState);
    session.markSignedIn();
    session.markSignedOut();
  });

  afterEach(() => vi.useRealTimers());

  async function open() {
    const fixture = TestBed.createComponent(SignInAgainDialog);

    server.expectOne('/api/auth/status').flush({ sign_in_pause_seconds: null });
    await fixture.whenStable();

    const element = fixture.nativeElement as HTMLElement;
    const field = () => element.querySelector<HTMLInputElement>('input[type="password"]');

    return { fixture, element, field };
  }

  async function type(field: HTMLInputElement, text: string) {
    field.value = text;
    field.dispatchEvent(new Event('input'));
  }

  it('drops the typed password when closed, sends nothing and comes back at the next press', async () => {
    const { fixture, element, field } = await open();

    vi.useFakeTimers();

    await type(field()!, 'half typed');
    element.querySelector<HTMLButtonElement>('button[aria-label="Close"]')!.click();
    fixture.detectChanges();

    expect(field()).toBeNull();
    server.expectNone('/api/auth/sign-in');

    const save = document.createElement('button');

    save.setAttribute('appButton', '');
    document.body.append(save);
    save.click();
    vi.runAllTimers();
    fixture.detectChanges();

    expect(field()!.value).toBe('');

    save.remove();
  });

  it('says welcome back when another tab has signed in', async () => {
    await open();

    window.dispatchEvent(new Event('focus'));
    server.expectOne('/api/app-info').flush({ mode: 'real' });

    expect(session.signedOut()).toBe(false);
    expect(TestBed.inject(Messages).messages()).toHaveLength(1);
  });

  it('stays, without a word, while there is still no sign-in', async () => {
    await open();

    window.dispatchEvent(new Event('focus'));
    server.expectOne('/api/app-info').flush({}, { status: 401, statusText: 'x' });

    expect(TestBed.inject(Messages).messages()).toEqual([]);
  });

  it('checks anew after its own sign-in, also while an earlier check hangs', async () => {
    const { fixture, element, field } = await open();

    window.dispatchEvent(new Event('focus'));
    server.expectOne('/api/app-info');

    await type(field()!, 'a made up password');
    element.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    server.expectOne('/api/health').flush({});
    server.expectOne('/api/auth/sign-in').flush(null);
    server.expectOne('/api/app-info').error(new ProgressEvent('error'));
    await fixture.whenStable();

    expect(field()!.readOnly).toBe(false);
  });
});
