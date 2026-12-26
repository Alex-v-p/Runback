import type { MenuItem } from '../layers/menus';
import { FileMenuFacts, FileMenuPlace, fileMenu } from './file-menu';

const recording: FileMenuFacts = {
  kind: 'video',
  states: [],
  sizeBytes: 4_864_000_000,
  hasGame: true,
  resumeAtMs: 4_360_000,
};

const entries = (items: MenuItem[]) => items.map((item) => (item === 'divider' ? item : item.id));

const reasons = (items: MenuItem[]) =>
  Object.fromEntries(
    items.flatMap((item) =>
      item !== 'divider' && item.reason ? [[item.id, item.reason] as const] : [],
    ),
  );

const menu = (facts: Partial<FileMenuFacts> = {}, place: Partial<FileMenuPlace> = {}) =>
  fileMenu({ ...recording, ...facts }, { unreachable: false, inList: true, ...place });

describe('fileMenu', () => {
  it('lists a recording in the order of the board', () => {
    expect(entries(menu())).toEqual([
      'resume',
      'playFromStart',
      'divider',
      'saveToBookmarks',
      'showInFolder',
      'showInGame',
      'divider',
      'fixGame',
      'addToPlaythrough',
      'copyLink',
      'download',
      'divider',
      'select',
      'details',
      'history',
      'hide',
    ]);
  });

  it('opens a picture and links it, instead of playing and adding to a playthrough', () => {
    const items = entries(menu({ kind: 'image', resumeAtMs: null }));

    expect(items.slice(0, 2)).toEqual(['open', 'divider']);
    expect(items).toContain('linkToRecording');
    expect(items).not.toContain('addToPlaythrough');
  });

  it('leaves out what never fits', () => {
    const items = entries(
      menu(
        { resumeAtMs: null, hasGame: false, sizeBytes: 0 },
        { inList: false, onOwnFolderPage: true },
      ),
    );

    for (const absent of [
      'resume',
      'showInGame',
      'showInFolder',
      'download',
      'select',
      'details',
    ]) {
      expect(items).not.toContain(absent);
    }
  });

  it('greys changes and fetching the original while Runback is away, not playing', () => {
    expect(Object.keys(reasons(menu({}, { unreachable: true })))).toEqual([
      'saveToBookmarks',
      'fixGame',
      'addToPlaythrough',
      'download',
      'hide',
    ]);
  });

  it('gives play and download the first reason that fits', () => {
    const away = menu({ states: ['cantBeReached', 'notReady'] });

    expect(reasons(away)).toEqual({
      resume: 'Can’t be reached now',
      playFromStart: 'Can’t be reached now',
      download: 'Can’t be reached now',
    });
    expect(reasons(menu({ states: ['notReady'] }))).toEqual({
      resume: 'Not ready yet',
      playFromStart: 'Not ready yet',
    });
    expect(reasons(menu({ states: ['cantBeReached'], play: { readableElsewhere: true } }))).toEqual(
      {},
    );
  });

  it('asks for a game before a playthrough, and never greys Open', () => {
    expect(reasons(menu({ hasGame: false }))).toEqual({
      addToPlaythrough: 'Choose a game first',
    });
    expect(reasons(menu({ kind: 'pdf', states: ['cantBeReached'] }))['open']).toBeUndefined();
  });

  it('keeps Hide greyed, also to show again', () => {
    const last = menu({ states: ['hidden'] }).at(-1);

    expect(last).toMatchObject({ id: 'showAgain', blocked: true });
  });
});
