import { hideReach } from './hide';

describe('hideReach', () => {
  const files = [{ entryId: 'original' }, { entryId: 'copy' }];

  it('takes the whole recording, but only the one file of a folder row', () => {
    expect(hideReach('elsewhere', files[1], files)).toEqual(['original', 'copy']);
    expect(hideReach('folderRow', files[1], files)).toEqual(['copy']);
  });
});
