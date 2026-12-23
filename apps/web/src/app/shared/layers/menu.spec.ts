import { TestBed } from '@angular/core/testing';

import { MenuOutlet } from './menu-outlet';
import { Menus } from './menus';

describe('Menu', () => {
  async function opened() {
    const fixture = TestBed.createComponent(MenuOutlet);
    const menus = TestBed.inject(Menus);
    const anchor = document.body.appendChild(document.createElement('button'));

    document.body.append(fixture.nativeElement);

    const answer = menus.open({
      title: 'Session 10.mp4',
      anchor,
      items: [
        { id: 'open', label: 'Open' },
        { id: 'resume', label: 'Resume', reason: 'Still recording' },
        'divider',
        { id: 'hide', label: 'Hide from library' },
      ],
    });

    await fixture.whenStable();

    const press = async (key: string) => {
      document.activeElement?.dispatchEvent(
        new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }),
      );
      await fixture.whenStable();
    };
    const focused = () => (document.activeElement as HTMLElement).dataset['label'];

    return { fixture, anchor, answer, press, focused };
  }

  afterEach(() => (document.body.innerHTML = ''));

  it('moves with arrows and letters, also onto greyed entries, and runs neither', async () => {
    const { press, focused } = await opened();

    expect(focused()).toBe('Open');

    await press('ArrowUp');
    expect(focused()).toBe('Hide from library');

    await press('r');
    expect(focused()).toBe('Resume');

    (document.activeElement as HTMLElement).click();
    expect(TestBed.inject(Menus).current()).not.toBeNull();
  });

  it('closes with Esc and gives the focus back', async () => {
    const { fixture, anchor, answer, press } = await opened();

    await press('Escape');
    await fixture.whenStable();

    expect(await answer).toBeNull();
    expect(document.activeElement).toBe(anchor);
  });
});
