import { formatAge, formatDate, formatRecorded, formatWatched } from './dates';

// 23 December 2026, 15:42 in Brussels.
const NOW = new Date('2026-12-23T14:42:00Z');

describe('dates', () => {
  it('takes the day in Brussels, not on the device', () => {
    expect(formatDate('2026-03-13T23:30:00Z')).toBe('14 March 2026');
    expect(formatDate('2026-09-14T12:00:00Z', 'short')).toBe('14 Sep 2026');
  });

  it.each([
    { origin: 'owner', precision: 'day', written: '14 March 2024' },
    { origin: 'file_name', precision: 'second', written: 'Probably 14 March 2024' },
    { origin: 'year_folder', precision: 'year', written: 'Probably 2024' },
  ] as const)('writes a $precision from $origin as "$written"', (date) => {
    const recorded = { local: '2024-03-14T23:50:00', ...date };

    expect(formatRecorded(recorded)).toBe(date.written);
  });

  it('says when there is no date', () => {
    expect(formatRecorded(null)).toBe('Date unknown');
  });

  it.each([
    { at: '2026-12-22T23:30:00Z', written: 'watched today' },
    { at: '2026-12-22T20:00:00Z', written: 'watched yesterday' },
    { at: '2026-12-16T12:00:00Z', written: 'watched 16 December' },
    { at: '2025-12-16T12:00:00Z', written: 'watched 16 December 2025' },
  ])('says "$written"', ({ at, written }) => {
    expect(formatWatched(at, NOW)).toBe(written);
  });

  it.each([
    { at: '2026-12-23T14:41:40Z', written: 'just now' },
    { at: '2026-12-23T14:30:00Z', written: '12 min ago' },
    { at: '2026-12-23T11:00:00Z', written: '3 h ago' },
    { at: '2026-12-22T20:10:00Z', written: 'yesterday' },
    { at: '2026-12-18T10:00:00Z', written: '18 December 2026' },
  ])('gives the age "$written"', ({ at, written }) => {
    expect(formatAge(at, NOW)).toBe(written);
  });
});
