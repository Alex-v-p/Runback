import type { MenuItem } from '../layers/menus';
import { FolderMenuFacts, folderMenu } from './folder-menu';

const folder: FolderMenuFacts = { leftOut: false, hasOneGame: true, hasFilesDirectly: true };

const entries = (items: MenuItem[]) => items.map((item) => (item === 'divider' ? item : item.id));

const reasonOf = (items: MenuItem[], id: string) =>
  items.flatMap((item) => (item !== 'divider' && item.id === id ? [item.reason] : []))[0];

describe('folderMenu', () => {
  it('lists a folder in the order of the board', () => {
    expect(entries(folderMenu(folder, { unreachable: false }))).toEqual([
      'open',
      'showInGame',
      'divider',
      'fixGame',
      'checkNow',
      'copyLink',
      'copyPath',
      'divider',
      'select',
      'history',
      'leaveOut',
    ]);
  });

  it('has four entries for a left out folder', () => {
    const items = folderMenu({ ...folder, leftOut: true }, { unreachable: false });

    expect(entries(items)).toEqual(['includeAgain', 'copyLink', 'copyPath', 'history']);
  });

  it('says why it can’t check or select', () => {
    const items = folderMenu(
      { ...folder, away: true, hasFilesDirectly: false },
      { unreachable: false },
    );

    expect(reasonOf(items, 'checkNow')).toBe('Can’t be reached now');
    expect(reasonOf(items, 'select')).toBe('Nothing to select');
    expect(reasonOf(folderMenu(folder, { unreachable: true }), 'checkNow')).toBe(
      'Runback can’t be reached',
    );
    expect(entries(folderMenu(folder, { unreachable: false, inSearch: true }))).not.toContain(
      'select',
    );
  });
});
