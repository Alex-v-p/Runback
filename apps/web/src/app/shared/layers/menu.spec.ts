import { Component, inject, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { Messages } from '../../core/messages/messages';
import { WindowSize } from '../../core/navigation/window-size';
import { Dialog } from './dialog';
import { MenuOutlet } from './menu-outlet';
import { Menus } from './menus';
import { MessageOutlet } from './message-outlet';

@Component({
  imports: [Dialog, MenuOutlet],
  template: `
    <button type="button" id="dots">More</button>

    @if (renaming()) {
      <app-dialog heading="Rename" (closed)="renaming.set(false)"><input /></app-dialog>
    }

    <app-menu-outlet />
  `,
})
class RenameHost {
  readonly menus = inject(Menus);
  readonly renaming = signal(false);
}

@Component({
  imports: [MenuOutlet, MessageOutlet],
  template: '<app-menu-outlet /><app-message-outlet />',
})
class PageHost {}

describe('Menu', () => {
  const phone = signal(false);

  beforeEach(() => {
    phone.set(false);
    TestBed.configureTestingModule({
      providers: [{ provide: WindowSize, useValue: { phone } }],
    });
  });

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

  it('gives the focus back after a dialog that was opened from the menu', async () => {
    const fixture = TestBed.createComponent(RenameHost);
    const { menus, renaming } = fixture.componentInstance;
    const element = document.body.appendChild(fixture.nativeElement as HTMLElement);
    const dots = element.querySelector<HTMLElement>('#dots')!;

    void menus
      .open({ title: 'Game', anchor: dots, items: [{ id: 'rename', label: 'Rename' }] })
      .then((chosen) => renaming.set(chosen === 'rename'));
    await fixture.whenStable();

    element.querySelector<HTMLElement>('[role="menuitem"]')?.click();
    await fixture.whenStable();
    expect(document.activeElement).toBe(element.querySelector('dialog input'));

    renaming.set(false);
    await fixture.whenStable();
    expect(document.activeElement).toBe(dots);
  });

  it('closes before the dialog under it, also when the focus is outside the menu', async () => {
    const fixture = TestBed.createComponent(RenameHost);
    const { menus, renaming } = fixture.componentInstance;
    const element = document.body.appendChild(fixture.nativeElement as HTMLElement);

    renaming.set(true);
    await fixture.whenStable();

    const field = element.querySelector<HTMLElement>('dialog input')!;

    void menus.open({ title: 'Game', anchor: field, items: [{ id: 'open', label: 'Open' }] });
    await fixture.whenStable();
    field.focus();
    field.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }),
    );

    expect(menus.current()).toBeNull();
    expect(renaming()).toBe(true);
  });

  it.each([true, false])(
    'closes when the window becomes that of a phone or of a desktop, to phone: %s',
    async (toPhone) => {
      phone.set(!toPhone);

      const { fixture, anchor, answer } = await opened();

      phone.set(toPhone);
      await fixture.whenStable();

      expect(TestBed.inject(Menus).current()).toBeNull();
      expect(await answer).toBeNull();
      expect(document.querySelector('[role="menu"]')).toBeNull();
      expect(document.activeElement).toBe(anchor);
    },
  );

  it('has the regions for messages in the sheet of the phone, which makes the page inert', async () => {
    phone.set(true);

    const fixture = TestBed.createComponent(PageHost);
    const element = document.body.appendChild(fixture.nativeElement as HTMLElement);
    const anchor = document.body.appendChild(document.createElement('button'));

    void TestBed.inject(Menus).open({
      title: 'Menu',
      anchor,
      items: [{ id: 'open', label: 'Open' }],
    });
    await fixture.whenStable();
    TestBed.inject(Messages).failed('It wasn’t saved.');
    await fixture.whenStable();

    expect(element.querySelector('dialog [role="alert"]')?.textContent).toBe('It wasn’t saved.');
  });

  it('keeps Tab inside the sheet of the phone, between the cross and the entries', async () => {
    phone.set(true);

    const { press, focused } = await opened();

    await press('ArrowDown');
    await press('Tab');

    expect(document.activeElement?.getAttribute('aria-label')).toBe('Close');

    await press('Tab');

    expect(focused()).toBe('Resume');
    expect(TestBed.inject(Menus).current()).not.toBeNull();
  });
});
