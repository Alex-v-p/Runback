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

  it('says there was no answer after 10 seconds, and offers no repeat yet', () => {
    const failures: unknown[] = [];
    const { request } = send(save(), failures);

    vi.advanceTimersByTime(10_000);

    expect(request.cancelled).toBe(true);
    expect((failures[0] as ApiError).code).toBe(NO_ANSWER);
    expect(mayTryAgain(failures[0])).toBe(false);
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
});
