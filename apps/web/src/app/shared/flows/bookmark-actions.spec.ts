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
});
