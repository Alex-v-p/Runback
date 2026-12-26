import { noteMenu } from './note-menu';

const ids = (about: 'recording' | 'playthrough', hasGame: boolean) =>
  noteMenu({ about, hasGame }, { unreachable: false }).map((item) =>
    item === 'divider' ? item : item.id,
  );

describe('noteMenu', () => {
  it('has no folder for the note of a playthrough', () => {
    expect(ids('recording', true)).toContain('showInFolder');
    expect(ids('playthrough', false)).toEqual(['open', 'change', 'copyLink', 'divider', 'remove']);
  });
});
