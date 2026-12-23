import { BookmarkMenuFacts, bookmarkMenu } from './bookmark-menu';

const moment: BookmarkMenuFacts = {
  target: 'moment',
  positionMs: 4_356_000,
  states: [],
  hasGame: true,
};

const labels = (facts: Partial<BookmarkMenuFacts>, inSaved = false) =>
  bookmarkMenu({ ...moment, ...facts }, { unreachable: false, inSaved }).map((item) =>
    item === 'divider' ? item : item.label,
  );

describe('bookmarkMenu', () => {
  it('plays a second and copies a link to it', () => {
    expect(labels({}, true)).toEqual([
      'Play from 1:12:36',
      'Name or change…',
      'Copy link to this second',
      'Show in folder',
      'Show in game',
      'divider',
      'Select',
      'Remove bookmark',
    ]);
  });

  it('opens a page or a whole file', () => {
    expect(labels({ target: 'page', positionMs: null })[0]).toBe('Open');
    expect(labels({ target: 'page' })).toContain('Copy link to this page');
    expect(labels({ target: 'file' })).toContain('Copy link');
  });

  it('greys Play from for a bookmark of the earlier version', () => {
    const [play] = bookmarkMenu(
      { ...moment, play: { earlierVersionBookmark: true, changeLookedAt: true } },
      { unreachable: false },
    );

    expect(play).toMatchObject({ reason: 'This file changed' });
  });
});
