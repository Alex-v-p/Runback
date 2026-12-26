import type { MenuItem } from '../layers/menus';
import { GameMenuFacts, gameMenu } from './game-menu';

const game: GameMenuFacts = {
  next: { name: 'Session 14', resumeAtMs: 6_636_000, states: [] },
  folders: 6,
  hasPictures: true,
};

const entries = (items: MenuItem[]) =>
  items.map((item) => (item === 'divider' ? item : item.label));

describe('gameMenu', () => {
  it('names the recording to resume and counts the folders', () => {
    expect(entries(gameMenu(game, { unreachable: false })).slice(0, 2)).toEqual([
      'Resume Session 14 at 1:50:36',
      'Show its 6 folders',
    ]);
  });

  it('plays the newest when nothing was left halfway, and nothing without recordings', () => {
    const newest = { ...game, next: { ...game.next!, resumeAtMs: null } };

    expect(entries(gameMenu(newest, { unreachable: false }))[0]).toBe('Play the newest');

    const none = entries(gameMenu({ ...game, next: null, folders: 1 }, { unreachable: false }));

    expect(none[0]).toBe('Show its folder');
    expect(none).not.toContain('Organise playthroughs');
  });

  it('greys the cover without pictures', () => {
    const items = gameMenu({ ...game, hasPictures: false }, { unreachable: false });
    const cover = items.find((item) => item !== 'divider' && item.id === 'changeCover');

    expect(cover).toMatchObject({ reason: 'No pictures yet' });
  });
});
