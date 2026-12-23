import { effect, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { NavigationStart, Router } from '@angular/router';
import { Subject } from 'rxjs';

import { ServerStatus } from '../../core/server/server-status';
import { SharedLook } from '../../core/refresh/shared-look';
import { ListPart, createLongList } from './long-list';

describe('createLongList', () => {
  let answers: Subject<ListPart<string>>[];
  let cursors: (string | null)[];
  let look: () => void;
  let navigation: { id: number; trigger: string; extras: object };
  let events: Subject<unknown>;

  beforeEach(() => {
    answers = [];
    cursors = [];
    sessionStorage.clear();
    navigation = { id: 2, trigger: 'imperative', extras: {} };
    events = new Subject();
    TestBed.configureTestingModule({
      providers: [
        {
          provide: Router,
          useValue: {
            events,
            currentNavigation: () => navigation,
            lastSuccessfulNavigation: () => null,
          },
        },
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

  const list = (key?: () => string) =>
    TestBed.runInInjectionContext(() =>
      createLongList<string>({
        fetch: (cursor) => {
          const answer = new Subject<ListPart<string>>();

          cursors.push(cursor);
          answers.push(answer);

          return answer;
        },
        idOf: (item) => item,
        key,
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

  /** As a later look, read in between as a page would. */
  const lookAgain = (files: { items: () => string[] }, part: ListPart<string>) => {
    look();
    answer(part);
    files.items();
  };

  it('lets what is gone leave, and counts only what is new', () => {
    const files = list();

    answer({ items: names(0, 60), next_cursor: 'two' });
    files.items();
    lookAgain(files, { items: [...names(0, 30), ...names(31, 30)], next_cursor: 'two' });

    expect(files.items()).toEqual([...names(0, 30), ...names(31, 29)]);
    expect(files.newCount()).toBe(0);

    lookAgain(files, { items: ['new', ...names(0, 30), ...names(31, 29)], next_cursor: 'two' });

    expect(files.items()).toHaveLength(59);
    expect(files.newCount()).toBe(1);
  });

  it('sees that the last item of the first part is gone', () => {
    const files = list();

    answer({ items: names(0, 60), next_cursor: 'two' });
    files.items();
    lookAgain(files, { items: [...names(0, 59), 'item 60'], next_cursor: 'two' });

    expect(files.items()).toEqual(names(0, 59));
    expect(files.newCount()).toBe(0);
  });

  it('takes an item out of a later part without calling it new', () => {
    const files = list();

    answer({ items: names(0, 60), next_cursor: 'two' });
    files.loadMore();
    answers[1].next({ items: names(60, 20), next_cursor: null });
    files.remove(['item 70', 'item 3']);

    expect(files.items()).toHaveLength(78);
    expect(files.newCount()).toBe(0);
  });

  it('forgets the old subject on restart, also when nobody read in between', () => {
    const files = list();

    answer({ items: ['a'], next_cursor: 'two' });
    expect(files.items()).toEqual(['a']);

    files.restart();
    answer({ items: ['b'], next_cursor: null });

    expect(files.items()).toEqual(['b']);
    expect(files.hasMore()).toBe(false);
  });

  it('can be restarted from an effect that follows the address', () => {
    const files = list();
    const filter = signal('a');

    TestBed.runInInjectionContext(() =>
      effect(() => {
        filter();
        files.restart();
      }),
    );
    TestBed.tick();
    answer({ items: ['a'], next_cursor: null });
    TestBed.tick();

    expect(cursors).toHaveLength(2);
    expect(files.items()).toEqual(['a']);
  });

  it('shows that the next part takes long, gives up and can replace the request', () => {
    vi.useFakeTimers();

    const files = list();

    answer({ items: names(0, 60), next_cursor: 'two' });
    files.loadMore();

    vi.advanceTimersByTime(10_000);
    expect(files.morePhase()).toBe('slow');

    files.tryAgain();
    expect(cursors).toEqual([null, 'two', 'two']);
    expect(answers[1].observed).toBe(false);

    vi.advanceTimersByTime(60_000);
    expect(files.moreFailed()).toBe(true);
    expect(files.loadingMore()).toBe(false);

    vi.useRealTimers();
  });

  describe('height', () => {
    let scrolled: ReturnType<typeof vi.spyOn>;

    beforeEach(() => {
      vi.useFakeTimers();
      scrolled = vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined);
    });

    afterEach(() => {
      scrolled.mockRestore();
      vi.useRealTimers();
    });

    const kept = (count: number) =>
      sessionStorage.setItem('runback.list.files', JSON.stringify({ count, scrollY: 900 }));

    const comeBackTo = (trigger: string) => {
      navigation = { id: 3, trigger, extras: {} };

      const files = list(() => 'files');

      answer({ items: names(0, 60), next_cursor: 'two' });
      TestBed.tick();

      return files;
    };

    it('comes back after Back when the first part is enough', () => {
      kept(60);
      comeBackTo('popstate');
      vi.runOnlyPendingTimers();

      expect(scrolled).toHaveBeenCalledWith(0, 900);
    });

    it('loads the later parts first', () => {
      kept(80);
      comeBackTo('popstate');

      expect(cursors).toEqual([null, 'two']);

      answer({ items: names(60, 20), next_cursor: null });
      vi.advanceTimersByTime(0);

      expect(scrolled).toHaveBeenCalledWith(0, 900);
    });

    it('starts at the top on a new visit', () => {
      kept(80);
      comeBackTo('imperative');
      vi.runOnlyPendingTimers();

      expect(cursors).toEqual([null]);
      expect(scrolled).not.toHaveBeenCalled();
    });

    it('is kept when the page is left, before it is taken away', () => {
      comeBackTo('imperative');
      Object.defineProperty(window, 'scrollY', { value: 420, configurable: true });
      events.next(new NavigationStart(4, '/watch/1'));
      Object.defineProperty(window, 'scrollY', { value: 0, configurable: true });
      TestBed.resetTestingModule();

      expect(JSON.parse(sessionStorage.getItem('runback.list.files')!)).toEqual({
        count: 60,
        scrollY: 420,
      });
    });
  });
});
