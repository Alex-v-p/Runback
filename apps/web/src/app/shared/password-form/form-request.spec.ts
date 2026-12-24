import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, inject } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { ApiClient } from '../../core/api/api-client';
import { apiInterceptors } from '../../core/api/interceptors';
import { ServerStatus } from '../../core/server/server-status';
import { FORM_LINES, FormRequestOptions, createFormRequest } from './form-request';

describe('createFormRequest', () => {
  let server: HttpTestingController;

  const done = vi.fn();
  const firstTryWorked = vi.fn();
  const signedOut = vi.fn();

  beforeEach(() => {
    vi.useFakeTimers();
    vi.resetAllMocks();

    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(withInterceptors(apiInterceptors)),
        provideHttpClientTesting(),
        // After an unanswered change it looks for Runback by itself, which is not under test.
        { provide: ServerStatus, useValue: { check: vi.fn() } },
      ],
    });

    server = TestBed.inject(HttpTestingController);
  });

  afterEach(() => vi.useRealTimers());

  function form(extra: Partial<FormRequestOptions<unknown>> = {}) {
    @Component({ template: '' })
    class Host {
      private readonly api = inject(ApiClient);

      password = 'first';

      readonly request = createFormRequest<unknown>({
        send: (context) => this.api.post('/thing', { password: this.password }, context),
        busy: 'Saving…',
        unreachable: 'Nothing was saved.',
        failed: 'It wasn’t saved.',
        done,
        firstTryWorked,
        ...extra,
      });
    }

    const fixture = TestBed.createComponent(Host);
    const host = fixture.componentInstance;

    return { host, request: host.request };
  }

  /** Answers that Runback is there and gives the change that follows. */
  function sent() {
    server.expectOne('/api/health').flush({});

    return server.expectOne('/api/thing');
  }

  const numberOf = (call: ReturnType<typeof sent>) => call.request.headers.get('X-Request-Number');

  const refuse = (call: ReturnType<typeof sent>, status: number, code: string) =>
    call.flush({ code }, { status, statusText: 'Refused' });

  it('sends once however often it is pressed', () => {
    const { request } = form();

    request.submit();
    request.submit();
    const call = sent();
    request.submit();

    expect(request.busy()).toBe('Saving…');
    server.expectNone('/api/health');

    call.flush(null);

    expect(done).toHaveBeenCalledTimes(1);
    expect(request.waiting()).toBe(false);
  });

  it('sends nothing when Runback does not say within 2 seconds that it is there', () => {
    const { request } = form();

    request.submit();
    server.expectOne('/api/health');
    vi.advanceTimersByTime(2_000);

    server.expectNone('/api/thing');
    expect(request.line()?.text).toBe('Nothing was saved.');
    expect(request.waiting()).toBe(false);
  });

  it('after no answer says so, and repeats with the same number also when changed', () => {
    const { host, request } = form();

    request.submit();
    const first = sent();
    vi.advanceTimersByTime(10_000);

    expect(request.line()?.text).toBe(FORM_LINES.noAnswer);

    host.password = 'second';
    request.submit();
    const second = sent();

    expect(numberOf(second)).toBe(numberOf(first));

    refuse(second, 409, 'request_number_used');

    expect(firstTryWorked).toHaveBeenCalled();
  });

  it('claims nothing about saving while it cannot know', () => {
    const { request } = form();

    for (const [status, code] of [
      [503, 'database_unavailable'],
      [503, 'request_still_running'],
    ] as const) {
      request.submit();
      refuse(sent(), status, code);

      expect(request.line()?.text).toBe(FORM_LINES.noAnswer);
    }

    request.submit();
    server.expectOne('/api/health').error(new ProgressEvent('error'));
    expect(request.line()?.text).toBe(FORM_LINES.awayAfterNoAnswer);

    request.submit();
    refuse(sent(), 500, 'unexpected');
    expect(request.line()?.text).toBe(FORM_LINES.noAnswer);

    request.submit();
    const unknown = sent();
    refuse(unknown, 409, 'request_result_unknown');
    expect(request.line()?.text).toBe(FORM_LINES.unknown);

    request.submit();
    expect(numberOf(sent())).not.toBe(numberOf(unknown));
  });

  it('says that it failed when Runback answers so, and lets a form show its own refusals', () => {
    const { request } = form({ refused: (error) => error.code === 'wrong_password' });

    request.submit();
    refuse(sent(), 500, 'unexpected');
    expect(request.line()?.text).toBe('It wasn’t saved.');
    expect(request.line()?.problem).not.toBeNull();

    request.submit();
    refuse(sent(), 400, 'wrong_password');
    expect(request.line()).toBeNull();
  });

  it('takes a pause after a lost answer of setup or reset for a first try that worked', () => {
    const { request } = form({ answersWithSignIn: true });

    request.submit();
    sent();
    vi.advanceTimersByTime(10_000);

    request.submit();
    refuse(sent(), 429, 'too_many_attempts');

    expect(firstTryWorked).toHaveBeenCalled();
    expect(request.paused()).toBe(false);
  });

  it('counts a pause down, holds back presses and works again at 0', () => {
    const ended = vi.fn();
    const { request } = form({ pause: { ended } });

    request.submit();
    refuse(sent(), 429, 'too_many_attempts');
    server.expectOne('/api/auth/status').flush({ sign_in_pause_seconds: 62 });

    expect(request.pauseLeft()).toBe('1:02');
    expect(request.waiting()).toBe(true);

    request.submit();
    server.expectNone('/api/health');

    vi.advanceTimersByTime(62_001);

    expect(request.paused()).toBe(false);
    expect(ended).toHaveBeenCalled();
  });

  it('asks why the sign-in ended before a form says anything about it', () => {
    const { request } = form({ signedOut });

    request.submit();
    sent();
    vi.advanceTimersByTime(10_000);

    request.submit();
    refuse(sent(), 401, 'not_signed_in');
    expect(signedOut).not.toHaveBeenCalled();

    server.expectOne('/api/auth/status').flush({ signed_out_because: 'password_changed' });

    expect(signedOut).toHaveBeenCalledWith('password_changed', true);
  });
});
