import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { Subject } from 'rxjs';

import { ServerStatus } from '../server/server-status';
import { createHeldList } from './held-list';
import { SharedLook } from './shared-look';

describe('createHeldList', () => {
  const answers: Subject<string[]>[] = [];
  let look: () => void = () => undefined;

  function createList() {
    answers.length = 0;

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

    return TestBed.runInInjectionContext(() =>
      createHeldList(
        () => {
          const answer = new Subject<string[]>();

          answers.push(answer);

          return answer;
        },
        (item: string) => item,
      ),
    );
  }

  it('holds new items back, lets gone ones leave and puts a returning one back', () => {
    const list = createList();
    const answerWith = (items: string[]) => {
      answers.at(-1)?.next(items);

      return list.items();
    };

    expect(answerWith(['a', 'b', 'c'])).toEqual(['a', 'b', 'c']);

    look();

    expect(answerWith(['new', 'c', 'a'])).toEqual(['a', 'c']);
    expect(list.newCount()).toBe(1);

    look();

    expect(answerWith(['new', 'c', 'b', 'a'])).toEqual(['a', 'c', 'b']);

    list.showNew();

    expect(list.items()).toEqual(['new', 'c', 'b', 'a']);
    expect(list.newCount()).toBe(0);
  });

  it('puts a returning item behind its neighbour while new items are held back', () => {
    const list = createList();

    answers[0].next(['a', 'b']);
    list.items();
    look();
    answers[1].next(['b']);
    list.items();
    look();
    answers[2].next(['new 1', 'new 2', 'a', 'b']);

    expect(list.items()).toEqual(['a', 'b']);
  });

  it('forgets the old subject even if nobody reads it before the next answer', () => {
    const list = createList();

    answers[0].next(['a', 'shared']);

    expect(list.items()).toEqual(['a', 'shared']);

    list.load.restart();
    answers[1].next(['b', 'shared']);

    expect(list.items()).toEqual(['b', 'shared']);
    expect(list.newCount()).toBe(0);
  });
});
