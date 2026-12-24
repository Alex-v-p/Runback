import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { Address, addresses, readPlace, withHistory } from './addresses';
import { readFilters } from './filters';

describe('addresses', () => {
  function url({ commands, queryParams, fragment }: Address): string {
    const router = TestBed.inject(Router);

    return router.serializeUrl(router.createUrlTree(commands, { queryParams, fragment }));
  }

  beforeEach(() => TestBed.configureTestingModule({ providers: [provideRouter([])] }));

  it.each([
    { page: addresses.home(), expected: '/' },
    { page: addresses.newRecordings(), expected: '/new' },
    { page: addresses.noGame(), expected: '/games/none' },
    {
      page: addresses.playthrough('g', 'p', { toNote: true }),
      expected: '/games/g/playthroughs/p#note',
    },
    { page: addresses.organise('g', { ticked: 'all' }), expected: '/games/g/organise?ticked=all' },
    {
      page: addresses.watch('r', { positionMs: 4_360_000, file: 'f' }),
      expected: '/watch/r?t=4360000&file=f',
    },
    { page: addresses.view('f', { page: 2 }), expected: '/view/f?page=2' },
    {
      page: addresses.sources('recordings', 'other'),
      expected: '/settings/sources/recordings/other',
    },
    { page: addresses.filesThatNeedALook('missing'), expected: '/settings/sources/files#missing' },
    { page: addresses.setup('demo'), expected: '/setup/demo' },
    { page: addresses.passwordReset(), expected: '/reset' },
    { page: withHistory(addresses.view('f'), 'file:f'), expected: '/view/f?history=file:f' },
  ])('writes $expected', ({ page, expected }) => {
    expect(url(page)).toBe(expected);
  });

  it('keeps folder names as they are stored', () => {
    const address = addresses.folder('recordings', '2024/Terraria/Run A', {
      includeSubfolders: true,
    });

    expect(address.commands).toEqual(['/', 'folders', 'recordings', '2024', 'Terraria', 'Run A']);
    expect(address.queryParams).toEqual({ sub: '1' });
  });

  it('writes the place, filters and direction of a search', () => {
    const address = addresses.search({
      q: 'red warden',
      place: { kind: 'folder', sourceKey: 'recordings', path: '2024/Terraria' },
      filters: { year: ['2024', 'unknown'], state: [] },
      sort: { by: 'length', reversed: true },
    });

    expect(address.queryParams).toEqual({
      q: 'red warden',
      in: 'folder:recordings/2024/Terraria',
      year: '2024,unknown',
      sort: 'length-asc',
    });
  });

  it('keeps an unchanged saved search to its number', () => {
    expect(addresses.search({ saved: 's', q: 'drone' }).queryParams).toEqual({ saved: 's' });
    expect(addresses.search({ saved: 's', q: 'drone', edit: true }).queryParams).toEqual({
      saved: 's',
      q: 'drone',
      edit: '1',
    });
  });

  it('reads filters and the place back and drops unknown words', () => {
    const filters = readFilters({ length: '1h-3h,forever', from: '2023-03-01', to: 'soon' });

    expect(filters.length).toEqual(['1h-3h']);
    expect(filters.from).toBe('2023-03-01');
    expect(filters.to).toBeNull();
    expect(readPlace('folder:recordings/2024/Run: A')).toEqual({
      kind: 'folder',
      sourceKey: 'recordings',
      path: '2024/Run: A',
    });
  });
});
