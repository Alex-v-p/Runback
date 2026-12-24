import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { of } from 'rxjs';

import { ApiClient } from './api-client';
import { ApiError, NO_ANSWER } from './api-error';
import { BeforeNew, REPEATABLE, createChange, mayTryAgain } from './change';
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
    'sends nothing again after %s, but takes a new number for what may be repeated',
    (code) => {
      const failures: unknown[] = [];
      const once = save();
      const repeatable = createChange(
        (context) => api.post('/thing', null, context),
        REPEATABLE,
      );

      refuse(send(once, failures).request, 409, code);
      once.run().subscribe({ error: (error: unknown) => failures.push(error) });
      server.expectNone('/api/thing');
      expect(failures).toHaveLength(2);

      const first = send(repeatable);

      refuse(first.request, 409, code);
      expect(send(repeatable).number).not.toBe(first.number);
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

  describe('when the owner types on after a lost answer', () => {
    let text: string;
    let results: unknown[];
    let failures: unknown[];
    let asked: string[];

    beforeEach(() => {
      text = 'first';
      results = [];
      failures = [];
      asked = [];
    });

    /** `goesOn` is what the form answers when the earlier try is or may be saved. */
    function form(goesOn: boolean) {
      const beforeNew: BeforeNew<unknown> = (earlier) => {
        asked.push(earlier.kind);

        return of(goesOn);
      };
      const change = createChange((context) => api.post('/thing', { text }, context), beforeNew);
      const press = () =>
        change.run().subscribe({
          next: (result) => results.push(result),
          error: (error: unknown) => failures.push(error),
        });
      const type = (typed: string) => {
        text = typed;
        change.contentsChanged();
      };

      return { press, type };
    }

    const sent = () => {
      const request = server.expectOne('/api/thing');

      return {
        request,
        text: (request.request.body as { text: string }).text,
        number: request.request.headers.get('X-Request-Number'),
      };
    };

    /** Pressed, no answer, typed on and pressed again: the repeat of the open try. */
    function repeated(goesOn = true, typedBeforeTheAnswer = false) {
      const { press, type } = form(goesOn);

      press();

      const first = sent();

      if (typedBeforeTheAnswer) {
        type('second');
      }

      first.request.error(new ProgressEvent('error'));

      if (!typedBeforeTheAnswer) {
        type('second');
      }

      press();

      const repeat = sent();

      expect(repeat.text).toBe('first');
      expect(repeat.number).toBe(first.number);

      return { press, type, first, repeat };
    }

    it.each([false, true])(
      'saved: asks the form, then sends the new text (typed before the answer: %s)',
      (typedBeforeTheAnswer) => {
        const { first, repeat } = repeated(true, typedBeforeTheAnswer);

        repeat.request.flush('made');

        const next = sent();

        expect(asked).toEqual(['saved']);
        expect(next.text).toBe('second');
        expect(next.number).not.toBe(first.number);

        next.request.flush('changed');
        expect([results, failures]).toEqual([['changed'], []]);
      },
    );

    it('saved: ends with that where the form sends nothing after it', () => {
      repeated(false).repeat.request.flush('made');

      server.expectNone('/api/thing');
      expect([results, codes(failures)]).toEqual([['made'], [NO_ANSWER]]);
    });

    it('saved, its answer gone: never sends it as new, however often it is typed in', () => {
      const { press, type, repeat } = repeated(false);

      refuse(repeat.request, 409, 'request_saved');
      type('third');
      press();

      server.expectNone('/api/thing');
      expect(asked).toEqual(['savedWithoutAnswer', 'savedWithoutAnswer']);
      expect(codes(failures)).toEqual([NO_ANSWER, 'request_saved', 'request_saved']);
    });

    it('not saved: sends the new text, and only its answer counts', () => {
      const { first, repeat } = repeated();

      refuse(repeat.request, 422, 'invalid');

      const next = sent();

      expect(asked).toEqual([]);
      expect(next.text).toBe('second');
      expect(next.number).not.toBe(first.number);

      next.request.flush('made');
      expect([results, codes(failures)]).toEqual([['made'], [NO_ANSWER]]);
    });

    it('still running: says so, and asks about the first again at the next press', () => {
      const { press, type, first, repeat } = repeated();

      refuse(repeat.request, 503, 'request_still_running');
      server.expectNone('/api/thing');
      expect(codes(failures)).toEqual([NO_ANSWER, NO_ANSWER]);

      type('third');
      press();

      const again = sent();

      expect([again.text, again.number]).toEqual(['first', first.number]);

      again.request.flush('made');
      expect(sent().text).toBe('third');
    });

    it.each([
      [401, 'not_signed_in'],
      [403, 'csrf_failed'],
      [429, 'too_many_attempts'],
    ])('refused with %s before the number was looked at: the first stays open', (status, code) => {
      const { press, first, repeat } = repeated();

      refuse(repeat.request, status, code);

      expect((failures[1] as ApiError).afterNoAnswer).toBe(true);
      server.expectNone('/api/thing');

      press();
      expect(sent().number).toBe(first.number);
    });

    it('unknown: sends the new text only where the form says that it may', () => {
      refuse(repeated(false).repeat.request, 409, 'request_result_unknown');
      server.expectNone('/api/thing');
      expect(codes(failures)).toEqual([NO_ANSWER, 'request_result_unknown']);

      refuse(repeated(true).repeat.request, 409, 'request_result_unknown');
      expect(sent().text).toBe('second');
    });

    it('unknown: also when the server has forgotten it by then', () => {
      const { press, type } = form(false);

      press();
      sent().request.error(new ProgressEvent('error'));
      vi.advanceTimersByTime(15 * 60_000);
      type('second');
      press();

      server.expectNone('/api/thing');
      expect(codes(failures)).toEqual([NO_ANSWER, 'request_result_unknown']);
    });

    it('takes a second lost answer, that of the new text, as the open try', () => {
      const { press, type, repeat } = repeated();

      repeat.request.flush('made');

      const second = sent();

      second.request.error(new ProgressEvent('error'));
      type('third');
      press();

      const again = sent();

      expect([again.text, again.number]).toEqual(['second', second.number]);
    });
  });
});
