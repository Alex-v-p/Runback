import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { apiInterceptors } from '../../core/api/interceptors';
import { Messages } from '../../core/messages/messages';
import { ServerStatus } from '../../core/server/server-status';
import { BookmarkActions, RemovableBookmark } from './bookmark-actions';

const second: RemovableBookmark = {
  id: 'b1',
  target: 'moment',
  positionMs: 4_356_000,
  ofRecording: true,
  fileName: 'Session 10.mp4',
};

describe('BookmarkActions', () => {
  beforeEach(() =>
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(withInterceptors(apiInterceptors)),
        provideHttpClientTesting(),
        { provide: ServerStatus, useValue: { isAway: signal(false), check: () => undefined } },
      ],
    }),
  );

  const requests = () => TestBed.inject(HttpTestingController);

  const message = () => TestBed.inject(Messages).messages()[0];

  it('removes with an Undo that takes that change back', () => {
    TestBed.inject(BookmarkActions).remove(second);
    requests().expectOne('/api/library/bookmarks/b1').flush({ event_id: 'e1' });

    expect(message().text).toBe('Bookmark removed. The recording is untouched.');

    TestBed.inject(Messages).undoNewest();

    requests().expectOne('/api/library/undo/e1').flush(null);
  });

  it('names the second when removing failed', () => {
    TestBed.inject(BookmarkActions).remove(second);
    requests().expectOne('/api/library/bookmarks/b1').flush({}, { status: 500, statusText: 'x' });

    expect(message().text).toBe('The bookmark at 1:12:36 wasn’t removed.');
  });

  it('takes a bookmark that is gone already as removed', () => {
    const removed = vi.fn();

    TestBed.inject(BookmarkActions).remove(second, { removed });
    requests().expectOne('/api/library/bookmarks/b1').flush({}, { status: 404, statusText: 'x' });

    expect(removed).toHaveBeenCalled();
    expect(message().text).toBe('Bookmark removed. The recording is untouched.');
    expect(message().actions).toEqual([]);
  });

  it.each([
    {
      code: 'already_bookmarked',
      text: 'This can’t be undone any more, because there is a new bookmark at 1:12:36.',
    },
    {
      code: 'changed_since',
      text: 'This can’t be undone any more, because the bookmark at 1:12:36 was changed again.',
    },
  ])('offers no second try when Undo is refused as $code', ({ code, text }) => {
    TestBed.inject(BookmarkActions).remove(second);
    requests().expectOne('/api/library/bookmarks/b1').flush({ event_id: 'e1' });
    TestBed.inject(Messages).undoNewest();
    requests().expectOne('/api/library/undo/e1').flush({ code }, { status: 409, statusText: 'x' });

    expect(message().text).toBe(text);
    expect(message().actions).toEqual([]);
  });

  it('tells the page apart what was removed and what Undo restored', () => {
    const removed = vi.fn();
    const restored = vi.fn();

    TestBed.inject(BookmarkActions).remove(second, { removed, restored });
    requests().expectOne('/api/library/bookmarks/b1').flush({ event_id: 'e1' });
    TestBed.inject(Messages).undoNewest();
    requests().expectOne('/api/library/undo/e1').flush(null);

    expect(removed).toHaveBeenCalledTimes(1);
    expect(restored).toHaveBeenCalledTimes(1);
  });

  it('saves once while the first press still runs', () => {
    const actions = TestBed.inject(BookmarkActions);

    actions.saveWhole('f1', 'Map.png');
    actions.saveWhole('f1', 'Map.png');

    requests().expectOne('/api/library/bookmarks').flush({ event_id: null });
    actions.saveWhole('f1', 'Map.png');
    requests().expectOne('/api/library/bookmarks');
  });

  it('takes a lost answer of a saved Undo as undone, not as refused', () => {
    const restored = vi.fn();

    TestBed.inject(BookmarkActions).remove(second, { restored });
    requests().expectOne('/api/library/bookmarks/b1').flush({ event_id: 'e1' });
    TestBed.inject(Messages).undoNewest();
    requests()
      .expectOne('/api/library/undo/e1')
      .flush({ code: 'request_saved' }, { status: 409, statusText: 'x' });

    expect(restored).toHaveBeenCalled();
    expect(message().text).toContain('was saved');
  });
});
