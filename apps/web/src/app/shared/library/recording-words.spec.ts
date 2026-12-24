import { recordingWords } from './recording-words';

describe('recordingWords', () => {
  const facts = {
    name: 'Session 10.mp4',
    game: 'Terraria',
    playthrough: 'Run A',
    lengthMs: 10_000_000,
    positionMs: 4_300_000,
    recorded: null,
    lastWatchedAt: '2026-12-22T18:00:00Z',
  };

  const now = new Date('2026-12-23T18:00:00Z');

  it('puts the game first across the library, with the playthrough on Home only', () => {
    expect(recordingWords(facts, 'library', { now })).toEqual({
      title: 'Terraria',
      lines: ['Session 10.mp4, 1 h 35 min left'],
    });
    expect(recordingWords(facts, 'home', { now, showWatched: true })).toEqual({
      title: 'Terraria, Run A',
      lines: ['Session 10.mp4, 1 h 35 min left', 'watched yesterday'],
    });
  });

  it('puts the file name first inside a game, and for a file without a game', () => {
    expect(recordingWords(facts, 'group', { now }).title).toBe('Session 10.mp4');
    expect(recordingWords({ ...facts, game: null }, 'home', { now })).toEqual({
      title: 'Session 10.mp4',
      lines: ['1 h 35 min left'],
    });
  });

  it('writes Recently opened and a folder as a grid', () => {
    const recorded = { local: '2024-03-10T12:00:00', precision: 'day', origin: 'owner' } as const;

    expect(recordingWords({ ...facts, watched: true }, 'recent', { now })).toEqual({
      title: 'Session 10.mp4',
      lines: ['Terraria, Run A, watched'],
    });
    expect(recordingWords({ ...facts, recorded }, 'folder', { now }).lines).toEqual([
      '10 Mar 2024',
    ]);
  });

  it('gives each part a line of its own on a small card of the phone', () => {
    const words = recordingWords(facts, 'home', { now, showWatched: true, stacked: true });

    expect(words.lines).toEqual(['Session 10.mp4', '1 h 35 min left', 'watched yesterday']);
  });

  it('names the playthrough where no folder line says it', () => {
    const words = recordingWords(facts, 'library', { now, withoutFolderLine: true });

    expect(words.lines).toEqual(['Run A, Session 10.mp4, 1 h 35 min left']);
  });
});
