import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { ServerStatus } from '../../core/server/server-status';
import { createSelection } from './selection';
import { SelectionBar } from './selection-bar';

describe('SelectionBar', () => {
  async function bar() {
    TestBed.configureTestingModule({
      providers: [{ provide: ServerStatus, useValue: { isAway: signal(false) } }],
    });

    const items = signal([{ id: 'a', kind: 'video' as const, gameId: 'g' }]);
    const selection = TestBed.runInInjectionContext(() => createSelection({ items }));
    const fixture = TestBed.createComponent(SelectionBar);
    const save = vi.fn();

    fixture.componentRef.setInput('selection', selection);
    fixture.componentRef.setInput('handlers', { saveToBookmarks: save });
    selection.start(items()[0]);
    await fixture.whenStable();

    const button = (words: string) =>
      [...fixture.nativeElement.querySelectorAll('button')].find((each: HTMLElement) =>
        each.textContent?.includes(words),
      ) as HTMLElement | undefined;

    return { fixture, selection, save, button };
  }

  it('runs what the page handles and leaves out the rest', async () => {
    const { save, button } = await bar();

    button('Save to bookmarks')?.click();

    expect(save).toHaveBeenCalled();
    expect(button('Fix game')).toBeUndefined();
    expect(button('Hide')?.getAttribute('aria-disabled')).toBe('true');
  });

  it('has no actions and a waiting Done while it saves', async () => {
    const { fixture, selection, button } = await bar();

    selection.setWorking(true);
    await fixture.whenStable();
    button('Done')?.click();

    expect(button('Save to bookmarks')).toBeUndefined();
    expect(selection.active()).toBe(true);
  });

  it('moves the focus to Done while the pressed action is gone', async () => {
    const { fixture, selection, button } = await bar();

    document.body.appendChild(fixture.nativeElement);
    button('Save to bookmarks')?.focus();
    selection.setWorking(true);
    await fixture.whenStable();

    expect(document.activeElement).toBe(button('Done'));
    fixture.nativeElement.remove();
  });
});
