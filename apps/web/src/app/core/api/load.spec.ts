import { TestBed } from '@angular/core/testing';
import { effect, signal } from '@angular/core';
import { Subject } from 'rxjs';

import { SharedLook } from '../refresh/shared-look';
import { ServerStatus } from '../server/server-status';
import { SessionState } from '../session/session-state';
import { ApiError } from './api-error';
import { Load, LoadOptions, createLoad } from './load';

describe('createLoad', () => {
  let answers: Subject<string>[];
  let check: ReturnType<typeof vi.fn>;
  let look: (afterChange?: boolean) => void;

  beforeEach(() => {
    vi.useFakeTimers();
    answers = [];
    check = vi.fn();

    TestBed.configureTestingModule({
      providers: [
        { provide: ServerStatus, useValue: { check, isAway: signal(false) } },
        {
          provide: SharedLook,
          useValue: {
            register: (registered: (afterChange?: boolean) => void) => {
              look = registered;

              return () => undefined;
            },
          },
        },
      ],
    });
  });

  afterEach(() => vi.useRealTimers());

  function load(options: LoadOptions<string> = {}): Load<string> {
    return TestBed.runInInjectionContext(() =>
      createLoad(() => {
        const answer = new Subject<string>();

        answers.push(answer);

        return answer;
      }, options),
    );
  }

  const unreachable = new ApiError(0, 'unreachable', 'Gone', 'Gone');

  it('shows shapes after 0.3 s, says it is slow after 10 s and gives up after 60 s', () => {
    const page = load();

    vi.advanceTimersByTime(200);
    expect(page.phase()).toBe('waiting');

    vi.advanceTimersByTime(1_800);
    expect(page.phase()).toBe('shapes');

    vi.advanceTimersByTime(10_000);
    expect(page.phase()).toBe('slow');

    vi.advanceTimersByTime(49_000);
    expect(page.phase()).toBe('failed');
    expect(answers[0].observed).toBe(false);
  });

  it('keeps what is on screen when a later look fails', () => {
    const page = load();

    answers[0].next('first');
    vi.advanceTimersByTime(5_000);
    look();
    answers[1].error(unreachable);

    expect(page.phase()).toBe('ready');
    expect(page.value()).toBe('first');
    expect(check).toHaveBeenCalled();
  });

  it('loads a page that never loaded as soon as it is looked at again', () => {
    const page = load();

    answers[0].error(unreachable);
    expect(page.phase()).toBe('failed');

    look();
    answers[1].next('there');

    expect(page.value()).toBe('there');
    expect(page.error()).toBeNull();
  });

  it('leaves a part that failed for another reason to Try again', () => {
    const page = load();

    answers[0].error(new ApiError(500, 'internal', 'Failed', 'Failed'));
    look();

    expect(answers).toHaveLength(1);

    page.reload();

    expect(page.phase()).toBe('shapes');
    expect(answers).toHaveLength(2);
  });

  it('does not start a second request while one is running', () => {
    load();
    look();

    expect(answers).toHaveLength(1);
  });

  it('replaces a request that was sent before an own action', () => {
    const page = load();

    look(true);

    expect(answers[0].observed).toBe(false);

    answers[1].next('after the change');

    expect(page.value()).toBe('after the change');
  });

  it('keeps the time limit of a request that it replaces', () => {
    const page = load();

    vi.advanceTimersByTime(20_000);
    look(true);

    expect(page.phase()).toBe('slow');

    vi.advanceTimersByTime(40_000);

    expect(page.phase()).toBe('failed');
  });

  it('keeps the error on screen while it looks by itself', () => {
    const page = load();

    answers[0].error(unreachable);
    look();
    vi.advanceTimersByTime(20_000);

    expect(page.phase()).toBe('failed');
    expect(page.error()).toBe(unreachable);

    page.reload();

    expect(page.phase()).toBe('shapes');
  });

  it('does not tie an effect that restarts it to its own state', () => {
    const subject = signal('a');
    const page = load();

    TestBed.runInInjectionContext(() =>
      effect(() => {
        subject();
        page.restart();
      }),
    );
    TestBed.tick();
    vi.advanceTimersByTime(400);
    TestBed.tick();

    expect(page.phase()).toBe('shapes');
    expect(answers).toHaveLength(2);

    answers[1].next('there');
    TestBed.tick();

    expect(answers).toHaveLength(2);
  });

  it('asks again for what failed without a session once there is one', () => {
    load();
    TestBed.inject(SessionState).markSignedOut();
    answers[0].error(new ApiError(401, 'not_signed_in', 'No', 'No'));
    look();

    expect(answers).toHaveLength(1);

    TestBed.inject(SessionState).markSignedIn();
    look();

    expect(answers).toHaveLength(2);
  });

  it('tries after any failure where there is no Try again', () => {
    load({ retryFailed: true });
    answers[0].error(new ApiError(500, 'internal', 'Failed', 'Failed'));
    look();

    expect(answers).toHaveLength(2);
  });

  it('drops an answer that is older than what the page saved meanwhile', () => {
    const page = load();

    page.outdate();
    answers[0].next('old');

    expect(page.value()).toBeUndefined();

    answers[1].next('new');
    page.outdate();

    expect(page.value()).toBe('new');
    expect(answers).toHaveLength(2);
  });
});
