import { readQuery } from './activity-query';

describe('readQuery', () => {
  it('leaves out a range with a day that does not exist, or that ends before it starts', () => {
    const when = (value: string) => readQuery({ when: value }).when;

    expect(when('2026-13-01..')).toBeUndefined();
    expect(when('2026-02-31..2026-03-02')).toBeUndefined();
    expect(when('..2026-00-10')).toBeUndefined();
    expect(when('2026-12-20..2026-12-14')).toBeUndefined();
    expect(when('..')).toBeUndefined();
    expect(when('2026-12-14..2026-12-14')).toBe('2026-12-14..2026-12-14');
    expect(when('2024-02-29..')).toBe('2024-02-29..');
  });
});
