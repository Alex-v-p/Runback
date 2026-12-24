import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { ApiClient } from './api-client';
import { ApiError, NO_ANSWER } from './api-error';
import { createChange, mayTryAgain } from './change';
import { apiInterceptors } from './interceptors';

describe('changes', () => {
  let api: ApiClient;
  let server: HttpTestingController;

  beforeEach(() => {
    vi.useFakeTimers();
    TestBed.configureTestingModule({
      providers: [provideHttpClient(withInterceptors(apiInterceptors)), provideHttpClientTesting()],
    });

    api = TestBed.inject(ApiClient);
    server = TestBed.inject(HttpTestingController);
  });

  afterEach(() => vi.useRealTimers());

  /** Runs a try and returns the request number it was sent with and the request. */
  function send(change: ReturnType<typeof createChange>, failure: unknown[] = []) {
    change.run().subscribe({ error: (error: unknown) => failure.push(error) });

    const request = server.expectOne('/api/thing');

    return { request, number: request.request.headers.get('X-Request-Number') };
  }

  const save = () => createChange((context) => api.post('/thing', null, context));

  it('keeps one number for the tries of a press', () => {
    const change = save();
    const first = send(change);

    first.request.flush({}, { status: 500, statusText: 'Failed' });

    const second = send(change);

    expect(first.number).toBeTruthy();
    expect(second.number).toBe(first.number);
  });

  it('takes a new number after a change in the form, and after it worked', () => {
    const change = save();
    const first = send(change);

    first.request.flush({}, { status: 500, statusText: 'Failed' });
    change.contentsChanged();

    const second = send(change);

    second.request.flush({});

    expect(second.number).not.toBe(first.number);
    expect(send(change).number).not.toBe(second.number);
  });

  it('gives every change a number, and no read one', () => {
    api.delete('/thing').subscribe();
    api.get('/list').subscribe();

    expect(server.expectOne('/api/thing').request.headers.has('X-Request-Number')).toBe(true);
    expect(server.expectOne('/api/list').request.headers.has('X-Request-Number')).toBe(false);
  });

  it('says there was no answer after 10 seconds, and offers the repeat', () => {
    const failures: unknown[] = [];
    const { request } = send(save(), failures);

    vi.advanceTimersByTime(10_000);

    expect(request.cancelled).toBe(true);
    expect((failures[0] as ApiError).code).toBe(NO_ANSWER);
    expect(mayTryAgain(failures[0])).toBe(true);
  });

  it('treats a broken connection as no answer, but not a refusal', () => {
    const failures: unknown[] = [];

    send(save(), failures).request.error(new ProgressEvent('error'));
    send(save(), failures).request.flush(
      { code: 'nothing_changed' },
      { status: 409, statusText: 'Conflict' },
    );

    expect((failures[0] as ApiError).code).toBe(NO_ANSWER);
    expect((failures[1] as ApiError).code).toBe('nothing_changed');
    expect(mayTryAgain(failures[1])).toBe(true);
  });

  const codes = (failures: unknown[]) => failures.map((failure) => (failure as ApiError).code);

  const refuse = (request: ReturnType<typeof send>['request'], status: number, code: string) =>
    request.flush({ code }, { status, statusText: 'x' });

  it('repeats under the same number after a lost answer, also while the first still runs', () => {
    const failures: unknown[] = [];
    const change = save();
    const first = send(change, failures);

    vi.advanceTimersByTime(10_000);

    const second = send(change, failures);

    refuse(second.request, 503, 'request_still_running');

    const third = send(change, failures);

    expect(codes(failures)).toEqual([NO_ANSWER, NO_ANSWER]);
    expect([second.number, third.number]).toEqual([first.number, first.number]);
  });

  it('does not take a lost database as "not saved"', () => {
    const failures: unknown[] = [];

    refuse(send(save(), failures).request, 503, 'database_unavailable');

    expect(codes(failures)).toEqual([NO_ANSWER]);
  });

  it.each(['request_saved', 'request_result_unknown', 'request_number_used'])(
    'takes a new number after %s',
    (code) => {
      const change = save();
      const first = send(change);

      refuse(first.request, 409, code);

      expect(send(change).number).not.toBe(first.number);
    },
  );

  it('remembers the lost answer when a later try is refused for lack of a session', () => {
    const failures: unknown[] = [];
    const change = save();

    send(change, failures).request.error(new ProgressEvent('error'));
    refuse(send(change, failures).request, 401, 'not_signed_in');

    expect((failures[1] as ApiError).afterNoAnswer).toBe(true);
  });

  it('sends nothing once the server has forgotten the lost try', () => {
    const failures: unknown[] = [];
    const change = save();

    send(change, failures).request.error(new ProgressEvent('error'));
    vi.advanceTimersByTime(15 * 60_000);
    change.run().subscribe({ error: (error: unknown) => failures.push(error) });

    server.expectNone('/api/thing');
    expect(codes(failures)).toEqual([NO_ANSWER, 'request_result_unknown']);
  });

  it('reads how long a pause lasts from Retry-After', () => {
    const failures: unknown[] = [];

    send(save(), failures).request.flush(
      { code: 'too_many_tries' },
      { status: 429, statusText: 'x', headers: { 'Retry-After': '90' } },
    );

    expect((failures[0] as ApiError).retryAfterSeconds).toBe(90);
  });
});
