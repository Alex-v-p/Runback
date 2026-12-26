import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { apiInterceptors } from '../../../core/api/interceptors';
import { ServerStatus } from '../../../core/server/server-status';
import { SessionState } from '../../../core/session/session-state';
import { takeSignInNotice } from '../../../shared/sign-in-again/sign-in-notice';
import { PASSWORD_WORDS, PasswordSection } from './password-section';

@Component({ template: '' })
class AnyPage {}

const OLD = 'seven foxes on a roof';

const NEW = 'eight owls in the barn';

describe('PasswordSection', () => {
  let server: HttpTestingController;
  let fixture: ComponentFixture<PasswordSection>;
  let host: HTMLElement;
  let navigate: ReturnType<typeof vi.spyOn>;

  beforeEach(async () => {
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
    navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    TestBed.inject(SessionState).markSignedIn();
    fixture = TestBed.createComponent(PasswordSection);
    host = fixture.nativeElement;
    await fixture.whenStable();
  });

  const inputs = () => [...host.querySelectorAll<HTMLInputElement>('app-password-field input')];

  const button = (words: string) =>
    [...host.querySelectorAll<HTMLButtonElement>('button')].find(
      (each) => each.textContent?.trim() === words,
    )!;

  async function fill() {
    [OLD, NEW, NEW].forEach((value, index) => {
      inputs()[index].value = value;
      inputs()[index].dispatchEvent(new Event('input'));
    });
    await fixture.whenStable();
  }

  async function send(path: string) {
    server.expectOne('/api/health').flush({});

    const request = server.expectOne(path);

    await fixture.whenStable();

    return request;
  }

  async function askQuestion() {
    await fill();
    button('Change password').click();
    (await send('/api/auth/password/check')).flush(null);
    await fixture.whenStable();
  }

  async function change() {
    const yes = [...host.querySelectorAll<HTMLButtonElement>('dialog button')].at(-1)!;

    yes.click();

    return send('/api/auth/password');
  }

  const refuse = (status: number, code: string) =>
    [
      { code, title: code, detail: code },
      { status, statusText: code },
    ] as const;

  it('says a wrong current password at its field before any question', async () => {
    await fill();
    button('Change password').click();
    (await send('/api/auth/password/check')).flush(...refuse(422, 'wrong_password'));
    await fixture.whenStable();

    expect(host.textContent).toContain(PASSWORD_WORDS.wrong);
    expect(host.querySelector('app-dialog')).toBeNull();
  });

  it('asks once and leads to Sign in with the right words, keeping the way back', async () => {
    await askQuestion();

    expect(host.querySelector('app-dialog')).not.toBeNull();

    (await change()).flush(null);

    expect(navigate).toHaveBeenCalledWith(['/', 'sign-in']);
    expect(takeSignInNotice(window)).toBe('passwordChanged');
    expect(sessionStorage.getItem('runback.askedPage')).toBe('/settings/account');
    expect(TestBed.inject(SessionState).endedByOwner()).toBe(false);
  });

  it('holds Sign in again back while the change has no answer, and reads the reason of a 401', async () => {
    const session = TestBed.inject(SessionState);

    await askQuestion();
    (await change()).error(new ProgressEvent('error'));
    await fixture.whenStable();

    expect(session.signInAgainHeld()).toBe(true);

    // The repeat finds no session: the first try had worked.
    (await change()).flush(...refuse(401, 'not_signed_in'));
    server.expectOne('/api/auth/status').flush({ signed_out_because: 'password_changed' });
    await fixture.whenStable();

    expect(takeSignInNotice(window)).toBe('passwordChanged');
    expect(navigate).toHaveBeenCalledWith(['/', 'sign-in']);
  });

  it('asks why when the question is closed without an answer', async () => {
    await askQuestion();
    (await change()).error(new ProgressEvent('error'));
    await fixture.whenStable();

    button('Cancel').click();
    server.expectOne('/api/auth/status').flush({ signed_out_because: null });
    await fixture.whenStable();

    expect(TestBed.inject(SessionState).signInAgainHeld()).toBe(false);
    expect(navigate).not.toHaveBeenCalled();
  });

  it('keeps what was typed when saving fails', async () => {
    await askQuestion();
    (await change()).flush(...refuse(500, 'internal_error'));
    await fixture.whenStable();

    expect(host.textContent).toContain(PASSWORD_WORDS.failed);
    expect(inputs().map((input) => input.value)).toEqual([OLD, NEW, NEW]);
    expect(TestBed.inject(SessionState).signInAgainHeld()).toBe(false);
  });

  it('empties the current password during a pause and keeps the new ones', async () => {
    await fill();
    button('Change password').click();
    (await send('/api/auth/password/check')).flush(
      { code: 'too_many_attempts', title: 'x', detail: 'x' },
      { status: 429, statusText: 'x', headers: { 'Retry-After': '272' } },
    );
    await fixture.whenStable();

    expect(host.textContent).toContain('You can try again in 4:32.');
    expect(inputs().map((input) => input.value)).toEqual(['', NEW, NEW]);
  });
});
