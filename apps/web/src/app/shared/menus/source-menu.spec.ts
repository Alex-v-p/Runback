import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { Router, provideRouter } from '@angular/router';

import type { MenuSource } from '../../core/navigation/menu-facts';
import { ServerStatus } from '../../core/server/server-status';
import { sourceMenu } from './source-menu';
import { SOURCE_ACTIONS, SourceMenuProvider } from './source-menu-provider';

const source: MenuSource = {
  id: 's',
  key: 'recordings',
  name: 'Recordings',
  line: { text: '2024', tone: 'muted', sign: null, needsWarning: false },
  hasYears: true,
  checking: false,
};

describe('source menu', () => {
  const ids = (items: ReturnType<typeof sourceMenu>) =>
    items.map((item) => (item === 'divider' ? item : item.id));

  function provider(rename: (source: MenuSource) => void) {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: ServerStatus, useValue: { isAway: signal(false) } },
        { provide: SOURCE_ACTIONS, useValue: { rename } },
      ],
    });

    return TestBed.inject(SourceMenuProvider);
  }

  it('lists the entries of the board', () => {
    const items = sourceMenu({ hasYears: true, beingChecked: false }, { unreachable: false });

    expect(ids(items)).toEqual([
      'checkNow',
      'openInFolders',
      'divider',
      'rename',
      'chooseYears',
      'history',
      'divider',
      'stopUsing',
    ]);
  });

  it('offers only what something can do', () => {
    const rename = vi.fn();
    const menu = provider(rename);

    expect(ids(menu.items(source))).toEqual(['openInFolders', 'divider', 'rename', 'history']);

    menu.chosen(source, 'rename');
    expect(rename).toHaveBeenCalledWith(source);
  });

  it('opens the source in Folders', () => {
    const menu = provider(() => undefined);
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);

    menu.chosen(source, 'openInFolders');

    expect(navigate).toHaveBeenCalledWith(['/', 'folders', 'recordings'], { queryParams: {} });
  });
});
