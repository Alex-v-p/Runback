import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, inject } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { ApiClient } from '../../core/api/api-client';
import { apiInterceptors } from '../../core/api/interceptors';
import { QUIET_CHANGE } from '../../core/api/request-number';
import { ERROR_TEXT } from '../../core/format/errors';
import { ServerStatus } from '../../core/server/server-status';
import { SessionState } from '../../core/session/session-state';
import { FormOutcome, FormRequestOptions, createFormRequest, sharedLine } from './form-request';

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

  /** `savesNothing`: a form like Sign in or the check in Account. */
  function form({
    savesNothing = false,
    ...extra
  }: Partial<Omit<FormRequestOptions<unknown>, 'savesNothing'>> & { savesNothing?: boolean } = {}) {
    @Component({ template: '' })
    class Host {
      private readonly api = inject(ApiClient);

      password = 'first';

      readonly request = createFormRequest<unknown>({
        send: (context) => this.api.post('/thing', { password: this.password }, context),
        busy: 'Saving…',
        empty,
        tell: (outcome) => told.push(outcome),
        savesNothing: savesNothing ? () => [this.password] : undefined,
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
    expect(told).toEqual([{ kind: 'notReached', afterNoAnswer: false }]);
    expect(request.waiting()).toBe(false);
  });

  it('answerLost, then saved: a press with nothing changed repeats the try', () => {
    const { request } = form();

    const first = loseOne(request);

    expect(last()).toEqual({ kind: 'answerLost', repeatable: true });
    expect(sharedLine(last()!, 'Away.')).toBe(ERROR_TEXT.noAnswer);

    request.submit();
    const second = sent();

    expect(numberOf(second)).toBe(numberOf(first));

    second.flush(null);

    expect(last()).toEqual({ kind: 'saved', result: null });
  });

  it.each([
    ['setup and reset', { answersWithSignIn: true }],
    ['sign in', { savesNothing: true }],
    ['the check in Account', { savesNothing: true, withSession: true }],
  ])('never sends a replaced password again after a lost answer: %s', (_, extra) => {
    const { host, request } = form(extra);

    loseOne(request);
    host.password = 'second';
    request.submit();
    const next = sent();

    expect(next.request.body).toEqual({ password: 'second' });

    next.flush(null);

    server.expectNone('/api/thing');
    expect(last()).toEqual({ kind: 'saved', result: null });
  });

  it('setup and reset send what is typed now under the number of the open try', () => {
    const { host, request } = form({ answersWithSignIn: true });

    const first = loseOne(request);
    host.password = 'second';
    request.submit();
    const next = sent();

    expect(numberOf(next)).toBe(numberOf(first));

    // The server kept the first try, so it had been saved with the earlier password.
    refuse(next, 409, 'request_number_used');

    expect(last()).toEqual({ kind: 'savedEarlier' });
    expect(empty).toHaveBeenCalled();
  });

  it('a form that saves nothing gives other values a number of their own', () => {
    const { host, request } = form({ savesNothing: true });

    const first = loseOne(request);
    host.password = 'second';
    request.submit();

    expect(numberOf(sent())).not.toBe(numberOf(first));
  });

  it('a pause drops the open try of a sign-in, so typing anything does not answer it', () => {
    const { request } = form({ savesNothing: true, pause: { limit: 'signIn' } });

    const first = loseOne(request);
    request.pause(1);
    vi.advanceTimersByTime(1_001);

    request.submit();

    expect(numberOf(sent())).not.toBe(numberOf(first));
  });

  it('after 15 minutes a refusal no longer says that the open try was not saved', () => {
    const { request } = form({ answersWithSignIn: true });

    loseOne(request);
    vi.advanceTimersByTime(15 * 60_000);
    request.submit();
    refuse(sent(), 409, 'already_set_up');

    expect(last()).toMatchObject({ kind: 'refused', afterNoAnswer: true });
  });

  it('answerLost for a lost database and a busy first try, notReached claiming nothing', () => {
    const { request } = form();

    for (const code of ['database_unavailable', 'request_still_running']) {
      request.submit();
      refuse(sent(), 503, code);

      expect(last()).toEqual({ kind: 'answerLost', repeatable: true });
    }

    request.submit();
    server.expectOne('/api/health').error(new ProgressEvent('error'));

    expect(last()).toEqual({ kind: 'notReached', afterNoAnswer: true });
  });

  it.each([
    ['request_saved', { kind: 'savedEarlier' }],
    ['request_result_unknown', { kind: 'answerLost', repeatable: false }],
    ['request_number_used', { kind: 'answerLost', repeatable: false }],
  ])('takes %s as the shared rule does', (code, outcome) => {
    const { request } = form();

    request.submit();
    refuse(sent(), 409, code);

    expect(last()).toEqual(outcome);
  });

  it('can be sent again after an unknown result, and a refusal then claims nothing', () => {
    const { request } = form();

    request.submit();
    refuse(sent(), 409, 'request_result_unknown');

    request.submit();
    refuse(sent(), 409, 'already_set_up');

    expect(last()).toMatchObject({
      kind: 'refused',
      code: 'already_set_up',
      afterNoAnswer: true,
    });
  });

  it('refused after a lost answer says so when the server never looked at the number', () => {
    const { request } = form();

    loseOne(request);
    request.submit();
    refuse(sent(), 429, 'too_many_attempts');

    expect(last()).toMatchObject({ kind: 'refused', afterNoAnswer: true });
    expect(empty).not.toHaveBeenCalled();
  });

  it('refused: a wrong code never pauses or greys a form without a pause', () => {
    const { request } = form({ answersWithSignIn: true });

    request.submit();
    refuse(sent(), 429, 'too_many_attempts');
    request.pause(60);

    expect(last()).toMatchObject({ kind: 'refused', code: 'too_many_attempts' });
    expect(request.waiting()).toBe(false);
  });

  it.each([
    [401, 'sign_in_failed', {}],
    [429, 'too_many_attempts', { 'Retry-After': '60' }],
  ])(
    'savedEarlier: setup and reset answered with %i after a lost answer',
    (status, code, header) => {
      const { request } = form({ answersWithSignIn: true });

      loseOne(request);
      request.submit();
      refuse(sent(), status, code, header);

      expect(last()).toEqual({ kind: 'savedEarlier' });
    },
  );

  it('paused: counts down, holds back presses and works again at 0', () => {
    const started = vi.fn();
    const ended = vi.fn();
    const { request } = form({ pause: { limit: 'signIn', started, ended } });

    request.submit();
    refuse(sent(), 429, 'too_many_attempts', { 'Retry-After': '62' });

    expect(last()).toEqual({
      kind: 'paused',
      limit: 'signIn',
      seconds: 62,
      afterNoAnswer: false,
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

  it('signedOut: gives the reason that was read before the 401 was heard of', () => {
    TestBed.inject(SessionState).markSignedIn();
    const { request } = form({ withSession: true });

    loseOne(request);
    request.submit();
    refuse(sent(), 401, 'not_signed_in');

    expect(told).toHaveLength(1);

    server.expectOne('/api/auth/status').flush({ signed_out_because: 'password_changed' });

    expect(last()).toEqual({
      kind: 'signedOut',
      because: 'password_changed',
      afterNoAnswer: true,
    });
    expect(request.waiting()).toBe(false);
  });
});
