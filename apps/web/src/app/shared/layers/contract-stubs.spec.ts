/** What the empty contract files answer until their slices fill them. */

import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { AddToPlaythrough } from '../add-to-playthrough/add-to-playthrough';
import { playthroughNameError } from '../add-to-playthrough/new-playthrough';
import { decideInSources, decideShown } from '../decide-in-sources/decide-in-sources';
import { FixGame } from '../fix-game/fix-game';
import { ItemHistory } from '../history-panel/history-panel';
import { MenuHandlers, offered } from '../menus/menu-parts';
import { FileEntryId, fileMenu } from '../menus/file-menu';
import { SignOutQuestion } from '../sign-in-again/sign-out-question';

describe('contract stubs', () => {
  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
  });

  it('leave out the entry of a dialog that is not built', () => {
    const fixGame = TestBed.inject(FixGame);
    const addToPlaythrough = TestBed.inject(AddToPlaythrough);
    const handlers: MenuHandlers<FileEntryId> = {
      ...(fixGame.isBuilt ? { fixGame: () => {} } : {}),
      ...(addToPlaythrough.isBuilt ? { addToPlaythrough: () => {} } : {}),
      copyLink: () => {},
    };
    const items = fileMenu(
      { kind: 'video', states: [], sizeBytes: 1, hasGame: true },
      { unreachable: false },
    );

    const ids = offered(items, handlers).flatMap((item) => (item === 'divider' ? [] : [item.id]));

    expect(ids).toContain('copyLink');
    expect(ids).not.toContain('fixGame');
    expect(ids).not.toContain('addToPlaythrough');
  });

  it('let a sign-out go on', async () => {
    expect(await TestBed.inject(SignOutQuestion).ask()).toBe(true);
  });

  it('open the history of a source in Activity, and no panel for an item yet', () => {
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const history = TestBed.inject(ItemHistory);

    history.open('file:7');
    expect(navigate).not.toHaveBeenCalled();

    history.open('source:recordings');
    expect(navigate).toHaveBeenCalledWith(['/', 'activity'], {
      queryParams: { about: 'source:recordings' },
    });
  });

  it('lead Decide in Sources to the year, and hide it only on its own card in Check-up', () => {
    const year = {
      sourceKey: 'recordings',
      year: 2024,
      inCheck: true,
      hasUnreadableFolder: false,
      questionId: '7',
    };

    expect(decideInSources(year).commands).toEqual([
      '/',
      'settings',
      'sources',
      'recordings',
      '2024',
    ]);
    expect(decideShown(year, 'page')).toBe(true);
    expect(decideShown(year, 'checkUpCard')).toBe(false);
    expect(decideShown({ ...year, hasUnreadableFolder: true }, 'checkUpCard')).toBe(true);
  });

  it('refuse an empty, long or taken playthrough name', () => {
    const error = (name: string) => playthroughNameError(name, ['Snow base'], 'Minecraft');

    expect(error('  ')).toBe('Give it a name.');
    expect(error('a'.repeat(214))).toBe('Names can have 200 characters. This has 214.');
    expect(error(' snow BASE ')).toBe('Minecraft already has a playthrough called Snow base.');
    expect(error('a'.repeat(200))).toBeNull();
  });
});
