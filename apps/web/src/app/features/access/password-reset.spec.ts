import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { apiInterceptors } from '../../core/api/interceptors';
import { ServerStatus } from '../../core/server/server-status';
import { PasswordReset } from './password-reset';
import { RESET_WORDS } from './reset/reset-words';

@Component({ template: '' })
class AnyPage {}

describe('PasswordReset', () => {
  let server: HttpTestingController;

  beforeEach(() => {
    history.replaceState(null, '');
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

  async function open() {
    const fixture = TestBed.createComponent(PasswordReset);

    server.expectOne('/api/auth/status').flush({ setup_required: false, secure_cookies: false });
    await fixture.whenStable();

    const element = fixture.nativeElement as HTMLElement;
    const inputs = () => [...element.querySelectorAll<HTMLInputElement>('input:not([readonly])')];

    const fill = (...texts: string[]) =>
      texts.forEach((text, index) => {
        inputs()[index].value = text;
        inputs()[index].dispatchEvent(new Event('input'));
      });

    const press = async () => {
      element.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
      await fixture.whenStable();
    };

    return { fixture, element, inputs, fill, press };
  }

  const PASSWORD = 'a made up sentence';

  it('sends nothing while the code is short and puts the cursor there', async () => {
    const { inputs, fill, press } = await open();

    fill('ABCD-EF', PASSWORD, PASSWORD);
    await press();

    expect(document.activeElement?.getAttribute('name')).toBe(inputs()[0].name);
    server.expectNone('/api/health');
  });

  it('saves the code and the new password, says so and marks the entry for a reload', async () => {
    const { fixture, element, fill, press } = await open();

    fill('abcdefghjklmnpqr', PASSWORD, PASSWORD);
    await press();
    server.expectOne('/api/health').flush({});

    const call = server.expectOne('/api/auth/reset-password');

    expect(call.request.body).toEqual({ code: 'ABCD-EFGH-JKLM-NPQR', new_password: PASSWORD });

    call.flush(null);
    server.expectOne('/api/app-info').flush({ mode: 'real' });
    await fixture.whenStable();

    expect(element.querySelector('form')).toBeNull();
    expect(history.state.passwordSaved).toBe(true);
  });

  it('gives Home when the saved page is loaded again', async () => {
    history.replaceState({ passwordSaved: true }, '');

    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);

    TestBed.createComponent(PasswordReset);

    expect(navigate).toHaveBeenCalledWith(['/'], { replaceUrl: true });
  });

  it('calls a code wrong also after many wrong ones', async () => {
    const { element, fill, press } = await open();

    fill('abcdefghjklmnpqr', PASSWORD, PASSWORD);
    await press();
    server.expectOne('/api/health').flush({});

    // What the server answers from the sixth wrong code on: no Retry-After.
    server
      .expectOne('/api/auth/reset-password')
      .flush({ code: 'too_many_attempts' }, { status: 429, statusText: 'x' });
    await new Promise((resolve) => setTimeout(resolve));

    expect(element.querySelector('app-code-field')?.textContent).toContain(
      RESET_WORDS.wrongCodeAgain,
    );
  });

  it('opens Sign in when the first try had worked with what was typed then', async () => {
    const { fill, press } = await open();
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);

    fill('abcdefghjklmnpqr', PASSWORD, PASSWORD);
    await press();
    server.expectOne('/api/health').flush({});
    server
      .expectOne('/api/auth/reset-password')
      .flush({ code: 'request_number_used' }, { status: 409, statusText: 'x' });

    expect(navigate).toHaveBeenCalledWith(['/', 'sign-in']);
    expect(sessionStorage.getItem('runback.signInNotice')).toBe('firstTryWorked');
  });
});
