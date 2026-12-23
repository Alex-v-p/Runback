import {
  NO_FILTERS,
  apiFilters,
  filterChips,
  formatRange,
  normalFilters,
  setRange,
  toggleLength,
  toggleResolution,
  toggleYear,
} from './list-filters';

describe('list filters', () => {
  it('takes the range off for a year and the years off for a range', () => {
    const ranged = setRange({ ...NO_FILTERS, year: ['2024', 'unknown'] }, '2023-03-01', null);

    expect(ranged.year).toEqual(['unknown']);
    expect(toggleYear(ranged, '2025')).toMatchObject({ year: ['unknown', '2025'], from: null });
    expect(toggleYear(ranged, 'unknown').from).toBe('2023-03-01');
  });

  it('adds lengths that lie next to each other, and starts over at a gap', () => {
    const short = toggleLength(NO_FILTERS, 'under-10m');

    expect(toggleLength(short, '10m-1h').length).toEqual(['under-10m', '10m-1h']);
    expect(toggleLength(short, 'over-3h').length).toEqual(['over-3h']);
    expect(toggleLength(short, 'unknown').length).toEqual(['under-10m', 'unknown']);
  });

  it.each([
    { from: '2023-03-01', to: '2023-05-31', words: '1 Mar – 31 May 2023' },
    { from: '2022-11-01', to: '2023-01-31', words: '1 Nov 2022 – 31 Jan 2023' },
    { from: '2023-03-01', to: null, words: 'From 1 Mar 2023' },
    { from: null, to: '2023-05-31', words: 'Until 31 May 2023' },
    { from: '2025-10-11', to: '2025-10-11', words: '11 Oct 2025' },
  ])('writes the range as $words', ({ from, to, words }) => {
    expect(formatRange(from, to)).toBe(words);
  });

  it('gives a chip per filter that takes only that one off', () => {
    const filters = { ...NO_FILTERS, kind: ['video'], year: ['2024', '2025'] };
    const chips = filterChips(filters);

    expect(chips.map((chip) => chip.words)).toEqual(['Videos', '2024', '2025']);
    expect(chips[1].without).toEqual({ ...filters, year: ['2025'] });
  });

  it('asks the API with what it has', () => {
    const query = apiFilters(
      {
        ...NO_FILTERS,
        year: ['2024', 'unknown'],
        length: ['10m-1h', '1h-3h'],
        resolution: ['1080'],
        source: ['recordings'],
        state: ['not-ready', 'hidden'],
      },
      new Map([['recordings', 'source-1']]),
    );

    expect(query).toMatchObject({
      year: [2024],
      year_unknown: true,
      min_duration_ms: 600_000,
      max_duration_ms: 10_800_000,
      min_height: 721,
      max_height: 1200,
      source_id: ['source-1'],
      availability: ['not_checked', 'growing'],
      hidden_only: true,
    });
  });

  it('keeps one side when one in the middle is turned off, in the panel and by its chip', () => {
    const three = { ...NO_FILTERS, length: ['under-10m', '10m-1h', '1h-3h'] as const };
    const lengths = { ...three, length: [...three.length] };

    expect(toggleLength(lengths, '10m-1h').length).toEqual(['under-10m']);
    expect(filterChips(lengths)[1].without.length).toEqual(['under-10m']);

    const all = { ...NO_FILTERS, resolution: ['720' as const, '1080' as const, '1440' as const] };

    expect(toggleResolution(all, '1080').resolution).toEqual(['720']);
    expect(filterChips(all)[1].without.resolution).toEqual(['720']);
  });

  it('shows and asks only what can be asked of an address', () => {
    const address = {
      ...NO_FILTERS,
      from: '2023-13-01',
      length: ['1h-3h' as const, '10m-1h' as const],
      resolution: ['1440' as const, '720' as const],
      state: ['damaged' as const],
    };

    expect(normalFilters(address)).toMatchObject({
      from: null,
      length: ['10m-1h', '1h-3h'],
      resolution: ['720'],
      state: [],
    });
    expect(filterChips(address).map((chip) => chip.key)).toEqual([
      'length:10m-1h',
      'length:1h-3h',
      'resolution:720',
    ]);
    expect(apiFilters(address, new Map())).toMatchObject({
      min_duration_ms: 600_000,
      max_duration_ms: 10_800_000,
      max_height: 720,
    });
  });

  it('asks nothing while a chosen source is not known', () => {
    expect(apiFilters({ ...NO_FILTERS, source: ['old-key'] }, new Map())).toBeNull();
  });
});
