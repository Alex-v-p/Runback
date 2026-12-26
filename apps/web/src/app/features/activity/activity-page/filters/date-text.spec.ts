import { rangeWords, readDay } from './date-text';

describe('days as they are typed', () => {
  const today = '2026-12-23';

  it('reads the three ways, and takes the latest past day without a year', () => {
    expect(readDay('14 Dec 2026', today)).toBe('2026-12-14');
    expect(readDay('14-12-2026', today)).toBe('2026-12-14');
    expect(readDay('14/12', today)).toBe('2026-12-14');
    expect(readDay('30/12', today)).toBe('2025-12-30');
    expect(readDay('31 Nov 2026', today)).toBeNull();
    expect(readDay('yesterday', today)).toBeNull();
  });

  it('names a range on its chip', () => {
    expect(rangeWords('2026-12-14', '2026-12-20')).toBe('14 – 20 Dec 2026');
    expect(rangeWords('2026-11-28', '2026-12-03')).toBe('28 Nov – 3 Dec 2026');
    expect(rangeWords('2025-12-28', '2026-01-03')).toBe('28 Dec 2025 – 3 Jan 2026');
    expect(rangeWords('2026-12-14', '2026-12-14')).toBe('14 Dec 2026');
    expect(rangeWords('2026-12-14', '')).toBe('From 14 Dec 2026');
    expect(rangeWords('', '2026-12-20')).toBe('Until 20 Dec 2026');
  });
});
