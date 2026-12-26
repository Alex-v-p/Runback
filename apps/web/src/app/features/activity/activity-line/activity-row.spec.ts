import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { WindowSize } from '../../../core/navigation/window-size';
import { Menus } from '../../../shared/layers/menus';
import { historyLine } from '../../../shared/activity-line/activity-line.testing';
import { ENTRY_PANEL_IS_BUILT } from '../entry/entry-panel';
import { ActivityRow } from './activity-row';

describe('ActivityRow', () => {
  async function shown(changed: Parameters<typeof historyLine>[0], entryIsBuilt = true) {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: WindowSize, useValue: { phone: signal(false), wide: signal(true) } },
        { provide: ENTRY_PANEL_IS_BUILT, useValue: entryIsBuilt },
      ],
    });

    const fixture = TestBed.createComponent(ActivityRow);
    const element = fixture.nativeElement as HTMLElement;
    const button = (words: string) =>
      [...element.querySelectorAll('button')].find((each) => each.textContent?.trim() === words);

    fixture.componentRef.setInput('line', historyLine(changed));
    fixture.componentRef.setInput('now', new Date('2026-12-23T12:00:00Z'));
    await fixture.whenStable();

    return { fixture, element, button };
  }

  it('offers Undo only where the server can, and the entry can carry it out', async () => {
    const { button } = await shown({ can_undo: false });

    expect(button('Undo…')).toBeUndefined();
  });

  it('offers no Undo before the entry is built', async () => {
    const { button } = await shown({ can_undo: true }, false);

    expect(button('Undo…')).toBeUndefined();
  });

  it('opens the entry from Undo and undoes nothing itself', async () => {
    const { button } = await shown({ can_undo: true });
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);

    button('Undo…')!.click();

    expect(navigate).toHaveBeenCalledWith(['/', 'activity', 'line-1'], {
      queryParams: {},
      state: { fromList: true, toUndo: true },
    });
    TestBed.inject(HttpTestingController).expectNone((request) => request.method === 'POST');
  });

  it('marks a line it opens as opened from the list', async () => {
    const { element } = await shown({});
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigateByUrl').mockResolvedValue(true);

    element.querySelector('a')!.click();

    expect(navigate.mock.calls[0][1]?.state).toEqual({ fromList: true });
  });

  it('promises no entry before there is one, and keeps the line usable', async () => {
    const { fixture, element } = await shown({ part_count: 7 }, false);
    const open = vi.spyOn(TestBed.inject(Menus), 'open').mockResolvedValue(null);
    const dots = element.querySelector<HTMLButtonElement>('[aria-haspopup="menu"]')!;

    fixture.componentRef.setInput('words', ['session']);
    await fixture.whenStable();
    dots.click();

    expect(element.querySelector('a')).toBeNull();
    expect(element.querySelector('app-icon[data-arrow]')).toBeNull();
    const offered = open.mock.calls[0][0].items.map((item) =>
      typeof item === 'string' ? item : item.id,
    );

    expect(offered).toContain('details');
    expect(offered).not.toContain('open');
    expect(offered).not.toContain('link');
    // The arrow keys go from line to line by this.
    expect(dots.hasAttribute('data-roving')).toBe(true);
    expect(element.querySelector('.text-accent')?.textContent).toBe('Session');
  });

  it('shows the first files of a check, the new ones first', async () => {
    const { fixture, element, button } = await shown({
      action: 'scan.finished',
      kind: 'found-files',
      changes: { added: 6 },
      part_count: 1,
    });
    const http = TestBed.inject(HttpTestingController);

    button('Show the 7 files')!.click();
    await fixture.whenStable();

    http.expectOne('/api/activity/line-1/new-files?limit=3').flush({
      items: [
        { id: 'f1', name: 'one.png', is_there: true },
        { id: 'f2', name: 'two.png', is_there: true },
      ],
    });
    http
      .expectOne((request) => request.url === '/api/activity')
      .flush({
        items: [historyLine({ id: 'part', context: { file: { id: 'f9', name: 'gone.mp4' } } })],
      });
    await fixture.whenStable();

    const names = [...element.querySelectorAll('li')].map((row) => row.textContent?.trim());

    expect(names).toEqual(['one.png', 'two.png', 'gone.mp4']);
    expect(element.textContent).toContain('Show all 7 files');
  });

  it('offers no files under a line that names its one file', async () => {
    const { element } = await shown({
      action: 'game.corrected',
      kind: 'games',
      title: 'Marked Session 10.mp4 as Not a game',
      context: { file: { id: 'f1', name: 'Session 10.mp4' } },
      part_count: 2,
    });

    expect(element.textContent).not.toContain('Show the');

    const open = vi.spyOn(TestBed.inject(Menus), 'open').mockResolvedValue(null);

    element.querySelector<HTMLButtonElement>('[aria-haspopup="menu"]')!.click();

    expect(JSON.stringify(open.mock.calls[0][0].items)).toContain('Show Session 10.mp4');
  });

  it('counts the bookmarks of a line about bookmarks', async () => {
    const { button } = await shown({ title: 'Added 3 bookmarks', part_count: 3 });

    expect(button('Show the 3 bookmarks')).toBeDefined();
  });
});
