import { savedSearchMenu } from './saved-search-menu';

const ids = (onOwnPage: boolean) =>
  savedSearchMenu({ unreachable: false, onOwnPage }).map((item) =>
    item === 'divider' ? item : item.id,
  );

describe('savedSearchMenu', () => {
  it('leaves out Open and Change on the page of that search', () => {
    expect(ids(false)).toEqual(['open', 'rename', 'change', 'copyLink', 'divider', 'remove']);
    expect(ids(true)).toEqual(['rename', 'copyLink', 'divider', 'remove']);
  });
});
