import { formatHours, formatLength, formatPosition, formatTimeLeft } from './durations';

describe('durations', () => {
  it('writes a position with its hours', () => {
    expect(formatPosition(552_900)).toBe('0:09:12');
    expect(formatPosition(10_051_000)).toBe('2:47:31');
    expect(formatLength(null)).toBe('Length unknown');
  });

  it.each([
    { left: 59_999, written: 'less than 1 min left' },
    { left: 58 * 60_000 + 29_000, written: '58 min left' },
    { left: 87 * 60_000, written: '1 h 27 min left' },
    { left: 59.7 * 60_000, written: '1 h left' },
    { left: 0, written: 'watched' },
  ])('writes $left ms left as "$written"', ({ left, written }) => {
    expect(formatTimeLeft(left)).toBe(written);
  });

  it('counts totals in hours', () => {
    expect(formatHours(3_600_000)).toBe('1 hour');
    expect(formatHours(120 * 3_600_000)).toBe('120 hours');
  });
});
