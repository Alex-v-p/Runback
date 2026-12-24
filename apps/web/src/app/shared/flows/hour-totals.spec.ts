import { totalsWords } from './hour-totals';

describe('totalsWords', () => {
  it('says each thing only when it applies', () => {
    expect(totalsWords({ recordings: 47, totalMs: 432_000_000 })).toEqual({
      total: '47 recordings, 120 hours',
      countedTwice: null,
      leftOut: null,
    });
    expect(
      totalsWords({
        recordings: 47,
        totalMs: 432_000_000,
        countedTwiceMs: 7_200_000,
        hiddenMs: 10_800_000,
        unknownLength: 2,
      }),
    ).toMatchObject({
      countedTwice: 'Up to 2 hours may be counted twice',
      leftOut: '3 hours are hidden. 2 recordings have no known length.',
    });
  });

  it('writes less than an hour in minutes', () => {
    const words = totalsWords({ recordings: 1, totalMs: 0, countedTwiceMs: 1_920_000 });

    expect(words.countedTwice).toBe('Up to 32 minutes may be counted twice');
    expect(totalsWords({ recordings: 1, totalMs: 0, hiddenMs: 3_600_000 }).leftOut).toBe(
      '1 hour is hidden.',
    );
  });
});
