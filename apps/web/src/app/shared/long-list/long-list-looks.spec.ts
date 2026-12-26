import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { NEVER, Observable } from 'rxjs';

import { SharedLook } from '../../core/refresh/shared-look';
import { ServerStatus } from '../../core/server/server-status';
import { ListPart, LongList, createLongList } from './long-list';

/** A list in the order of its keys, with cursors that name a place, as those of the API do. */
class ListServer {
  readonly keys = new Map<string, number>();

  /** Answers that are on their way; `quick` gives them at once. */
  readonly waiting: (() => void)[] = [];

  quick = true;

  withTotal = true;

  requests = 0;

  constructor(count: number) {
    for (let number = 0; number < count; number++) {
      this.keys.set(`item ${number}`, number * 1000);
    }
  }

  inOrder(): string[] {
    return [...this.keys.keys()].sort(
      (first, second) => this.placeOf(first) - this.placeOf(second),
    );
  }

  fetch(cursor: string | null, limit: number): Observable<ListPart<string>> {
    return new Observable((subscriber) => {
      this.requests++;

      const rest = this.inOrder().filter((id) => cursor === null || this.placeOf(id) > +cursor);
      const items = rest.slice(0, limit);
      const answer = () => {
        subscriber.next({
          items,
          next_cursor: rest.length > limit ? cursorAfterLast : null,
          total: this.withTotal ? total : null,
        });
        subscriber.complete();
      };
      const total = this.keys.size;
      const cursorAfterLast = items.length > 0 ? String(this.placeOf(items.at(-1)!)) : null;

      if (this.quick) {
        answer();
      } else {
        this.waiting.push(() => !subscriber.closed && answer());
      }
    });
  }

  answerOne(): void {
    this.waiting.shift()?.();
  }

  answerAll(): void {
    while (this.waiting.length > 0) {
      this.answerOne();
    }
  }

  private placeOf(id: string): number {
    return this.keys.get(id)!;
  }
}

/** Gives the same numbers for the same seed, so that a failure can be repeated. */
function randomFrom(seed: number): (below: number) => number {
  let state = seed;

  return (below) => {
    state = (Math.imul(state, 1_664_525) + 1_013_904_223) >>> 0;

    return Math.floor((state / 2 ** 32) * below);
  };
}

describe('a long list that is looked at again', () => {
  let look: (afterChange: boolean) => void;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        {
          provide: Router,
          useValue: {
            events: NEVER,
            currentNavigation: () => null,
            lastSuccessfulNavigation: () => null,
          },
        },
        { provide: ServerStatus, useValue: { check: vi.fn(), isAway: signal(false) } },
        {
          provide: SharedLook,
          useValue: {
            register: (registered: (afterChange: boolean) => void) => {
              look = registered;

              return () => undefined;
            },
          },
        },
      ],
    });
  });

  function listOf(server: ListServer): LongList<string> {
    return TestBed.runInInjectionContext(() =>
      createLongList<string>({
        fetch: (cursor, limit) => server.fetch(cursor, limit),
        idOf: (item) => item,
      }),
    );
  }

  /** With as many parts loaded, and what else the server then holds. */
  function loaded(count: number, parts: number) {
    const server = new ListServer(count);
    const files = listOf(server);

    for (let part = 1; part < parts; part++) {
      files.loadMore();
    }

    return { server, files };
  }

  const names = (from: number, to: number) =>
    Array.from({ length: to - from }, (_, index) => `item ${from + index}`);

  it('keeps everything when an item of a later part moves to the top', () => {
    const { server, files } = loaded(120, 2);

    server.keys.set('item 100', -1);
    look(false);

    expect(files.items()).toEqual(names(0, 120));
    expect(files.allCount()).toBe(120);

    files.showNew();

    expect(files.items()).toEqual(server.inOrder());
  });

  it('keeps an item that moves down past what is loaded, and shows it once', () => {
    const { server, files } = loaded(180, 2);

    server.keys.set('item 3', 1e9);
    look(false);

    expect(files.items()).toEqual(names(0, 120));

    look(false);
    expect(files.items()).toEqual(names(0, 120));

    files.loadMore();
    expect(files.items()).toEqual(names(0, 180));

    files.loadMore();
    expect(files.items()).toEqual(names(0, 180));
    expect(files.allCount()).toBe(180);

    files.showNew();
    expect(files.items()).toEqual(server.inOrder());
  });

  it('lets what is gone leave, also out of a later part', () => {
    const { server, files } = loaded(180, 2);

    server.keys.delete('item 30');
    server.keys.delete('item 119');
    look(false);

    expect(files.items()).toEqual(names(0, 119).filter((id) => id !== 'item 30'));
    expect(files.newCount()).toBe(0);
    expect(files.dropped()).toEqual(new Set(['item 30', 'item 119']));
  });

  it('puts an item of a later part back at its place after Undo', () => {
    const { server, files } = loaded(180, 2);

    server.keys.delete('item 80');
    files.remove(['item 80']);
    look(true);

    expect(files.items()).toHaveLength(119);

    server.keys.set('item 80', 80_000);
    look(true);

    expect(files.items()).toEqual(names(0, 120));
    expect(files.newCount()).toBe(0);
  });

  it('goes on with the next items once all that was loaded is removed', () => {
    const { server, files } = loaded(180, 1);

    names(0, 60).forEach((id) => server.keys.delete(id));
    files.remove(names(0, 60));
    look(true);

    expect(files.items()).toEqual(names(60, 120));
    expect(files.newCount()).toBe(0);
  });

  it('counts thousands of new ones without asking for them all', () => {
    const { server, files } = loaded(180, 2);

    for (let number = 0; number < 5000; number++) {
      server.keys.set(`new ${number}`, -5000 + number);
    }

    server.requests = 0;
    look(false);

    expect(server.requests).toBeLessThan(4);
    expect(files.items()).toEqual(names(0, 120));
    expect(files.newCount()).toBe(5000);

    files.showNew();

    while (files.hasMore()) {
      files.loadMore();
    }

    expect(files.items()).toEqual(server.inOrder());
  });

  const seeds = Array.from({ length: 60 }, (_, index) => index + 1);

  /** One thing that happens on the server, not by this list. */
  function changeServer(server: ListServer, random: (below: number) => number, step: number) {
    const ids = server.inOrder();
    const some = ids[random(ids.length)];
    // Between two items, before the first or after the last; never the place of another one.
    const place = random(ids.length + 20) * 1000 - 5000 + step + 0.5;
    const what = random(3);

    if (what === 0 || !some) {
      server.keys.set(`new ${step}`, place);
    } else if (what === 1) {
      server.keys.delete(some);
    } else {
      server.keys.set(some, place);
    }

    return what === 2 && some ? some : null;
  }

  /** Whatever happened before: with nothing left to load or to show, it is the server's list. */
  function expectServersList(files: LongList<string>, server: ListServer): void {
    while (files.hasMore()) {
      files.loadMore();
    }

    look(false);
    files.showNew();

    const all = server.inOrder();

    expect(files.items()).toEqual(all);
    expect(files.newCount()).toBe(0);
    expect(files.allCount()).toBe(all.length > 60 ? all.length : null);
  }

  it.each(seeds)('keeps its rules with one change before each look (%i)', (seed) => {
    const random = randomFrom(seed);
    const { server, files } = loaded(150 + random(100), 1);
    const moved = new Set<string>();

    for (let step = 1; step <= 60; step++) {
      const before = files.items();
      const ownAction = before.length > 0 && random(5) === 0;

      if (ownAction) {
        const id = before[random(before.length)];
        const place = server.keys.get(id);

        server.keys.delete(id);
        files.remove([id]);
        look(true);

        expect(files.items()).not.toContain(id);

        // Undo.
        if (place !== undefined && random(2) === 0) {
          server.keys.set(id, place);
          look(true);
        }
      } else {
        const id = changeServer(server, random, step);

        if (id) {
          moved.add(id);
        }

        if (random(4) === 0) {
          files.loadMore();
        }

        const shown = files.items();

        look(false);

        const after = files.items();
        const stillThere = shown.filter((each) => server.keys.has(each));

        // Nothing the server still has leaves, and nothing changes places.
        expect(after.filter((each) => stillThere.includes(each))).toEqual(stillThere);
      }

      const shown = files.items();
      const all = server.inOrder();

      expect(new Set(shown).size).toBe(shown.length);

      // What never moved stands in the order of the server.
      const unmoved = (ids: string[]) => ids.filter((id) => !moved.has(id) && server.keys.has(id));

      expect(unmoved(shown)).toEqual(unmoved(all).filter((id) => shown.includes(id)));

      if (!files.hasMore()) {
        expect(shown.length + files.newCount()).toBe(all.length);
        expect(shown.every((id) => server.keys.has(id))).toBe(true);
      }

      expect([null, all.length]).toContain(files.allCount());

      if (random(8) === 0) {
        files.showNew();

        const now = files.items();

        expect(now).toEqual(all.slice(0, now.length));
      }

      if (random(40) === 0) {
        files.restart();
        moved.clear();

        expect(files.items()).toEqual(all.slice(0, 60));
      }
    }

    expectServersList(files, server);
  });

  it.each(seeds)('ends up right when answers and changes cross (%i)', (seed) => {
    const random = randomFrom(seed);
    const { server, files } = loaded(100 + random(400), 1 + random(3));

    server.withTotal = random(2) === 0;
    server.quick = false;

    for (let step = 1; step <= 120; step++) {
      const what = random(8);

      if (what < 2) {
        changeServer(server, random, step);
      } else if (what === 2) {
        look(random(2) === 0);
      } else if (what === 3) {
        files.loadMore();
      } else if (what === 4 && random(3) === 0) {
        files.showNew();
      } else {
        server.answerOne();
      }

      expect(new Set(files.items()).size).toBe(files.items().length);
    }

    server.answerAll();
    server.quick = true;
    look(true);

    const all = server.inOrder();

    // Everything is on screen, counted as new, or comes with a next part.
    if (!files.hasMore()) {
      expect(files.items().length + files.newCount()).toBe(all.length);
    }

    expectServersList(files, server);
  });
});
