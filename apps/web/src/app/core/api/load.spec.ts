import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { Subject } from 'rxjs';

import { SharedLook } from '../refresh/shared-look';
import { ServerStatus } from '../server/server-status';
import { ApiError } from './api-error';
import { Load, createLoad } from './load';

describe('createLoad', () => {
  let answers: Subject<string>[];
  let check: ReturnType<typeof vi.fn>;
  let look: () => void;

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
            register: (registered: () => void) => {
              look = registered;

              return () => undefined;
            },
          },
        },
      ],
    });
  });

  afterEach(() => vi.useRealTimers());

  function load(): Load<string> {
    return TestBed.runInInjectionContext(() =>
      createLoad(() => {
        const answer = new Subject<string>();

        answers.push(answer);

        return answer;
      }),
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
});
