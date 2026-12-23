import { shortenName } from './names';

const LONG_NAME = 'MedalTVTerrariadotnet200102031425.recovered-20010405.mkv';

describe('shortenName', () => {
  it('leaves a name that fits as it is', () => {
    expect(shortenName('Session 10.mp4', 30)).toBe('Session 10.mp4');
  });

  it('keeps start, number and ending and cuts the middle', () => {
    const shortened = shortenName(LONG_NAME, 40);

    expect(shortened.startsWith('MedalTV')).toBe(true);
    expect(shortened).toContain('…');
    expect(shortened.endsWith('20010405.mkv')).toBe(true);
  });

  it('never cuts a number in two', () => {
    expect(shortenName(LONG_NAME, 16)).toBe('Meda…20010405.mkv');
    expect(shortenName('holiday world 123456789.mp4', 14)).toBe('holi…123456789.mp4');
  });

  it('keeps a number that stands in the middle', () => {
    const shortened = shortenName('evening 7 on the far side of the river.mp4', 20);

    expect(shortened).toBe('eveni…7 on the far side of the river.mp4');
  });
});
