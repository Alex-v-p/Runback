import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, inject } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { ApiClient } from '../../core/api/api-client';
import { ApiError } from '../../core/api/api-error';
import { apiInterceptors } from '../../core/api/interceptors';
import { QUIET_CHANGE } from '../../core/api/request-number';
import { ServerStatus } from '../../core/server/server-status';
import { FormOutcome, FormRequestOptions, createFormRequest } from './form-request';

describe('createFormRequest', () => {
  let server: HttpTestingController;
  let told: FormOutcome<unknown>[];

  const empty = vi.fn();

  beforeEach(() => {
    vi.useFakeTimers();
    vi.resetAllMocks();
    told = [];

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
        empty,
        tell: (outcome) => told.push(outcome),
        ...extra,
      });
    }

    const host = TestBed.createComponent(Host).componentInstance;

    return { host, request: host.request };
  }

  /** Answers that Runback is there and gives the change that follows. */
  function sent() {
    server.expectOne('/api/health').flush({});

    return server.expectOne('/api/thing');
  }

  type Call = ReturnType<typeof sent>;

  const numberOf = (call: Call) => call.request.headers.get('X-Request-Number');

  const refuse = (call: Call, status: number, code: string, headers = {}) =>
    call.flush({ code }, { status, statusText: 'Refused', headers });

  /** A press that gets no answer within 10 seconds. */
  function loseOne(request: { submit(): void }) {
    request.submit();
    const call = sent();
    vi.advanceTimersByTime(10_000);

    return call;
  }

  const last = () => told.at(-1);

  it('saved: empties the fields and stays at work until the form says it is ready', () => {
    const { request } = form();

    request.submit();
    request.submit();
    const call = sent();
    call.flush(null);

    expect(call.request.context.get(QUIET_CHANGE)).toBe(true);
    expect(empty).toHaveBeenCalledTimes(1);
    expect(told).toEqual([{ kind: 'saved', result: null }]);
    expect(request.busy()).toBe('Saving…');

    request.submit();
    server.expectNone('/api/health');

    request.ready();

    expect(request.waiting()).toBe(false);
  });

  it('notReached: sends nothing when Runback does not say within 2 seconds that it is there', () => {
    const { request } = form();

    request.submit();
    server.expectOne('/api/health');
    vi.advanceTimersByTime(2_000);

    server.expectNone('/api/thing');
    expect(told).toEqual([{ kind: 'notReached', earlierTryUnknown: false }]);
    expect(request.waiting()).toBe(false);
  });

  it('answerLost, then savedEarlier: the same number also after a change in the form', () => {
    const { host, request } = form();

    const first = loseOne(request);

    expect(last()).toEqual({ kind: 'answerLost', repeatable: true });

    host.password = 'second';
    request.submit();
    const second = sent();

    expect(numberOf(second)).toBe(numberOf(first));

    refuse(second, 409, 'request_number_used');

    expect(last()).toEqual({ kind: 'savedEarlier' });
    expect(empty).toHaveBeenCalled();
    expect(request.waiting()).toBe(true);
  });

  it('answerLost for a lost database, a busy first try and a failure after a lost answer', () => {
    const { request } = form();

    for (const [status, code] of [
      [503, 'database_unavailable'],
      [503, 'request_still_running'],
      [500, 'unexpected'],
    ] as const) {
      request.submit();
      refuse(sent(), status, code);

      expect(last()).toEqual({ kind: 'answerLost', repeatable: true });
    }

    request.submit();
    server.expectOne('/api/health').error(new ProgressEvent('error'));

    expect(last()).toEqual({ kind: 'notReached', earlierTryUnknown: true });
  });

  it('keeps saying that an earlier try may have worked, also after the server lost it', () => {
    const { request } = form();

    request.submit();
    const unknown = sent();
    refuse(unknown, 409, 'request_result_unknown');

    expect(last()).toEqual({ kind: 'answerLost', repeatable: false });

    request.submit();
    const next = sent();

    expect(numberOf(next)).not.toBe(numberOf(unknown));

    refuse(next, 409, 'already_set_up');

    expect(last()).toMatchObject({
      kind: 'refused',
      code: 'already_set_up',
      earlierTryUnknown: true,
    });
  });

  it('refused: a wrong code never pauses or greys a form without a pause', () => {
    const { request } = form({ answersWithSignIn: true });

    request.submit();
    refuse(sent(), 429, 'too_many_attempts');
    request.pause(60);

    server.expectNone('/api/auth/status');
    expect(last()).toMatchObject({ kind: 'refused', code: 'too_many_attempts' });
    expect(request.waiting()).toBe(false);
  });

  it('does not take a refused code after a lost answer for a try that worked', () => {
    const { request } = form({ answersWithSignIn: true });

    loseOne(request);
    request.submit();
    refuse(sent(), 429, 'too_many_attempts');

    expect(last()).toMatchObject({ kind: 'refused', earlierTryUnknown: true });
    expect(empty).not.toHaveBeenCalled();
  });

  it('savedEarlier: setup and reset after a lost answer and a refused password', () => {
    const { request } = form({ answersWithSignIn: true });

    loseOne(request);
    request.submit();
    refuse(sent(), 401, 'sign_in_failed');

    expect(last()).toEqual({ kind: 'savedEarlier' });
  });

  it('savedEarlier: setup and reset after a lost answer and the pause of signing in', () => {
    // ASSUMPTION(step-11): `ApiError.retryAfterSeconds`. Set here until the client reads the header.
    Object.defineProperty(ApiError.prototype, 'retryAfterSeconds', {
      configurable: true,
      get: () => 60,
    });

    try {
      const { request } = form({ answersWithSignIn: true });

      loseOne(request);
      request.submit();
      refuse(sent(), 429, 'too_many_attempts');

      expect(last()).toEqual({ kind: 'savedEarlier' });
    } finally {
      delete (ApiError.prototype as { retryAfterSeconds?: number }).retryAfterSeconds;
    }
  });

  it('paused: counts down, holds back presses and works again at 0', () => {
    const started = vi.fn();
    const ended = vi.fn();
    const { request } = form({ pause: { limit: 'signIn', started, ended } });

    request.submit();
    refuse(sent(), 429, 'too_many_attempts');
    server.expectOne('/api/auth/status').flush({ sign_in_pause_seconds: 62 });

    expect(last()).toEqual({
      kind: 'paused',
      limit: 'signIn',
      seconds: 62,
      earlierTryUnknown: false,
    });
    expect(started).toHaveBeenCalled();
    expect(request.pauseLeft()).toBe('1:02');
    expect(request.pauseSpoken()).toBe('1:02');

    request.submit();
    server.expectNone('/api/health');

    vi.advanceTimersByTime(1_000);
    expect(request.pauseSpoken()).toBe('1:02');

    vi.advanceTimersByTime(61_001);

    expect(request.paused()).toBe(false);
    expect(ended).toHaveBeenCalled();
  });

  it('paused without a time: says so, empties the password and stays usable', () => {
    const started = vi.fn();
    const { request } = form({ pause: { limit: 'passwordChange', started } });

    request.submit();
    refuse(sent(), 429, 'too_many_attempts');

    server.expectNone('/api/auth/status');
    expect(last()).toMatchObject({ kind: 'paused', limit: 'passwordChange', seconds: null });
    expect(started).toHaveBeenCalled();
    expect(request.waiting()).toBe(false);
  });

  it('never lets the time left go up when the clock of the device is set back', () => {
    const { request } = form({ pause: { limit: 'signIn' } });

    request.pause(272);
    vi.advanceTimersByTime(1_000);
    const before = request.pauseLeft();

    vi.setSystemTime(Date.now() - 300_000);
    vi.advanceTimersByTime(1_000);

    expect(request.pauseLeft() <= before).toBe(true);

    vi.advanceTimersByTime(1_000);

    expect(request.pauseLeft() < before).toBe(true);
  });

  it('signedOut: asks why before the form says anything', () => {
    const { request } = form({ withSession: true });

    loseOne(request);
    request.submit();
    refuse(sent(), 401, 'not_signed_in');

    expect(told).toHaveLength(1);

    server.expectOne('/api/auth/status').flush({ signed_out_because: 'password_changed' });

    expect(last()).toEqual({
      kind: 'signedOut',
      because: 'password_changed',
      earlierTryUnknown: true,
    });
    expect(request.waiting()).toBe(false);
  });
});
