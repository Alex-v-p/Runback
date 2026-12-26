import { apiDirection, chosenSort, readSort, sortKeys, sortMenu } from './sort';

describe('sort', () => {
  it('offers what fits the list', () => {
    expect(sortKeys({ page: 'search', hasWords: true, hasVideos: true })).toEqual([
      'best',
      'name',
      'recorded',
      'length',
      'size',
      'found',
    ]);
    expect(sortKeys({ page: 'game' })).toEqual(['name', 'recorded', 'found']);
    expect(sortKeys({ page: 'folder', onlyFolders: true })).toEqual(['name']);
  });

  it('reads and turns the order of an address', () => {
    expect(readSort('name-desc', 'name')).toEqual({ by: 'name', reversed: true });
    expect(readSort('length', 'name')).toEqual({ by: 'length', reversed: false });
    expect(readSort('size-desc', 'best')).toEqual({ by: 'best', reversed: false });
    expect(apiDirection({ by: 'length', reversed: true })).toBe('asc');
  });

  it('starts a new choice in its usual direction', () => {
    const turned = chosenSort({ by: 'name', reversed: false }, 'other');

    expect(turned.reversed).toBe(true);
    expect(chosenSort(turned, 'size')).toEqual({ by: 'size', reversed: false });
    expect(
      sortMenu({ page: 'search', hasWords: true }, { by: 'best', reversed: false }),
    ).not.toContain('divider');
  });
});
