import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { Subject } from 'rxjs';

import { ServerStatus } from '../server/server-status';
import { createHeldList } from './held-list';
import { SharedLook } from './shared-look';

describe('createHeldList', () => {
  it('holds new items back, lets gone ones leave and puts a returning one back', () => {
    const answers: Subject<string[]>[] = [];
    let look: () => void = () => undefined;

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

    const list = TestBed.runInInjectionContext(() =>
      createHeldList(
        () => {
          const answer = new Subject<string[]>();

          answers.push(answer);

          return answer;
        },
        (item) => item,
      ),
    );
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
});
