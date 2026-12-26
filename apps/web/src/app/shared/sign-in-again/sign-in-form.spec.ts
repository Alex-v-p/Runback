import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { apiInterceptors } from '../../core/api/interceptors';
import { ServerStatus } from '../../core/server/server-status';
import { createSignInForm } from './sign-in-form';

describe('createSignInForm', () => {
  let server: HttpTestingController;

  const signedIn = vi.fn();
  const control = { focus: vi.fn(), select: vi.fn() };

  beforeEach(() => {
    vi.useFakeTimers();
    vi.resetAllMocks();

    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(withInterceptors(apiInterceptors)),
        provideHttpClientTesting(),
        { provide: ServerStatus, useValue: { check: vi.fn() } },
      ],
    });

    server = TestBed.inject(HttpTestingController);
  });

  afterEach(() => vi.useRealTimers());

  function form() {
    @Component({ template: '' })
    class Host {
      readonly form = createSignInForm(signedIn);
    }

    const made = TestBed.createComponent(Host).componentInstance.form;

    made.attach(control);

    return made;
  }

  function send(made: ReturnType<typeof form>, password: string) {
    made.type(password);
    made.press();
    server.expectOne('/api/health').flush({});

    return server.expectOne('/api/auth/sign-in');
  }

  const refused = { status: 401, statusText: 'x' };

  it('sends nothing for an empty field and puts the cursor there', () => {
    const made = form();

    made.press();

    expect(made.error()).not.toBe('');
    expect(control.focus).toHaveBeenCalled();
    server.expectNone('/api/health');
  });

  it('selects a wrong password, keeps it, and forgets the refusal at the next change', () => {
    const made = form();

    send(made, 'wrong one').flush({ code: 'sign_in_failed' }, refused);

    expect(control.select).toHaveBeenCalled();
    expect(made.password()).toBe('wrong one');
    expect(made.error()).not.toBe('');
    expect(made.line()).toBeNull();

    made.type('wrong on');

    expect(made.error()).toBe('');
  });

  it('calls a password that is too long to be read a wrong one', () => {
    const made = form();

    send(made, 'x'.repeat(1025)).flush(
      { code: 'validation_failed' },
      { status: 422, statusText: 'x' },
    );

    expect(made.error()).not.toBe('');
    expect(made.line()).toBeNull();
    expect(control.select).toHaveBeenCalled();
  });

  it('empties the field for a pause and gives it the cursor at 0:00', () => {
    const made = form();

    send(made, 'sixth try').flush(
      { code: 'too_many_attempts' },
      { status: 429, statusText: 'x', headers: { 'Retry-After': '2' } },
    );

    expect(made.password()).toBe('');
    expect(made.request.paused()).toBe(true);

    vi.advanceTimersByTime(2_001);

    expect(made.request.paused()).toBe(false);
    expect(control.focus).toHaveBeenCalled();
  });

  it('empties the password once it has let the owner in', () => {
    const made = form();

    send(made, 'the right one').flush(null);

    expect(signedIn).toHaveBeenCalled();
    expect(made.password()).toBe('');
  });

  it('keeps nothing of a try without an answer once it is told to forget', () => {
    const made = form();
    const first = send(made, 'the same password');

    first.error(new ProgressEvent('error'));
    made.forget();

    const second = send(made, 'the same password');

    expect(second.request.headers.get('X-Request-Number')).not.toBe(
      first.request.headers.get('X-Request-Number'),
    );
  });
});
