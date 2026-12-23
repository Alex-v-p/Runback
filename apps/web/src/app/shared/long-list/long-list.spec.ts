import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Subject } from 'rxjs';

import { ServerStatus } from '../../core/server/server-status';
import { SharedLook } from '../../core/refresh/shared-look';
import { ListPart, createLongList } from './long-list';

describe('createLongList', () => {
  let answers: Subject<ListPart<string>>[];
  let cursors: (string | null)[];
  let look: () => void;

  beforeEach(() => {
    answers = [];
    cursors = [];
    sessionStorage.clear();
    TestBed.configureTestingModule({
      providers: [
        { provide: ServerStatus, useValue: { check: vi.fn(), isAway: signal(false) } },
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

  const list = () =>
    TestBed.runInInjectionContext(() =>
      createLongList<string>({
        fetch: (cursor) => {
          const answer = new Subject<ListPart<string>>();

          cursors.push(cursor);
          answers.push(answer);

          return answer;
        },
        idOf: (item) => item,
      }),
    );

  const names = (from: number, count: number) =>
    Array.from({ length: count }, (_, index) => `item ${from + index}`);

  const answer = (part: ListPart<string>) => answers.at(-1)?.next(part);

  it('adds part by part and says how many there are at the end', () => {
    const files = list();

    answer({ items: names(0, 60), next_cursor: 'two' });
    files.loadMore();
    files.loadMore();
    answer({ items: names(60, 20), next_cursor: null });

    expect(cursors).toEqual([null, 'two']);
    expect(files.items()).toHaveLength(80);
    expect(files.allCount()).toBe(80);
  });

  it('keeps what was loaded when a part fails, and tries that part again', () => {
    const files = list();

    answer({ items: names(0, 60), next_cursor: 'two' });
    files.loadMore();
    answers[1].error(new Error('gone'));
    files.loadMore();

    expect(files.moreFailed()).toBe(true);
    expect(files.items()).toHaveLength(60);
    expect(cursors).toEqual([null, 'two']);

    files.tryAgain();

    expect(cursors).toEqual([null, 'two', 'two']);
  });

  it('does not move when something new appears until it is asked to', () => {
    const files = list();

    answer({ items: ['a', 'b'], next_cursor: null });
    files.items();
    look();
    answer({ items: ['new', 'a', 'b'], next_cursor: null });

    expect(files.items()).toEqual(['a', 'b']);
    expect(files.newCount()).toBe(1);

    files.showNew();

    expect(files.items()).toEqual(['new', 'a', 'b']);
  });
});
