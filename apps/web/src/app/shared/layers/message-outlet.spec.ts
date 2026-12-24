import { Component, inject, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { Messages } from '../../core/messages/messages';
import { Dialog } from './dialog';
import { MessageOutlet } from './message-outlet';

@Component({
  imports: [Dialog, MessageOutlet],
  template: `
    <button type="button" id="before">Before</button>

    @if (open()) {
      <app-dialog heading="Rename" (closed)="open.set(false)"><input /></app-dialog>
    }

    <app-message-outlet />
  `,
})
class Host {
  readonly messages = inject(Messages);
  readonly open = signal(false);
}

describe('MessageOutlet', () => {
  async function shown() {
    const fixture = TestBed.createComponent(Host);
    const element = fixture.nativeElement as HTMLElement;
    const { messages, open } = fixture.componentInstance;

    // jsdom knows no popovers: it hides them all, and what is hidden can't take the focus.
    document.body.innerHTML = '<style>[popover] { display: block !important; }</style>';
    document.body.append(element);
    await fixture.whenStable();

    const before = element.querySelector<HTMLElement>('#before')!;

    before.focus();

    const press = async (key: string, more: KeyboardEventInit = {}) => {
      document.activeElement?.dispatchEvent(
        new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...more }),
      );
      await fixture.whenStable();
    };
    const buttons = () => [...element.querySelectorAll<HTMLElement>('[data-message] button')];

    return { fixture, element, messages, open, before, press, buttons };
  }

  afterEach(() => (document.body.innerHTML = ''));

  it('draws and says messages inside the open dialog, and on the page after it', async () => {
    const { fixture, element, messages, open } = await shown();
    const said = (place: string) => element.querySelector(`${place} [role="alert"]`)?.textContent;

    messages.failed('before');
    open.set(true);
    await fixture.whenStable();

    expect(element.querySelectorAll('[data-message]')).toHaveLength(1);
    expect(element.querySelector('dialog [data-message]')).not.toBeNull();

    messages.failed('refused');
    await fixture.whenStable();
    expect(said('dialog')).toBe('refused');

    // Said while the dialog closes: nobody has heard it yet.
    messages.failed('later');
    open.set(false);
    await fixture.whenStable();

    expect(element.querySelector('dialog')).toBeNull();
    expect(element.querySelectorAll('[data-message]')).toHaveLength(2);
    expect(said('app-message-outlet')).toBe('later');
  });

  it('gives the focus back to See details when its dialog closes', async () => {
    const { fixture, messages, open, buttons } = await shown();
    const seeDetails = () =>
      buttons().find((button) => button.textContent?.trim() === 'See details')!;

    messages.failed('refused', { seeDetails: () => open.set(true) });
    await fixture.whenStable();
    seeDetails().focus();
    seeDetails().click();
    await fixture.whenStable();

    open.set(false);
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));

    expect(messages.messages()).toHaveLength(1);
    expect(document.activeElement).toBe(seeDetails());
  });

  it('closes the message with Esc, not the dialog it is in', async () => {
    const { fixture, element, messages, open, press } = await shown();

    open.set(true);
    messages.failed('refused');
    await fixture.whenStable();
    await press('F8');
    await press('Escape');

    expect(messages.messages()).toHaveLength(0);
    expect(open()).toBe(true);
    expect(document.activeElement).toBe(element.querySelector('dialog input'));
  });

  it('keeps the focus in a message with Funny, which stays', async () => {
    const { fixture, messages, press, buttons } = await shown();

    messages.worked('saved', {
      actions: [{ label: 'Funny', run: () => undefined, pressed: false }],
    });
    await fixture.whenStable();
    await press('F8');
    buttons()[0].focus();
    buttons()[0].click();
    await fixture.whenStable();

    expect(document.activeElement).toBe(buttons()[0]);
  });

  it('gives the focus back when its message is undone with a key or replaced', async () => {
    const { fixture, messages, before, press } = await shown();

    messages.worked('saved', { undo: () => undefined });
    await fixture.whenStable();
    await press('F8');
    expect(document.activeElement).not.toBe(before);

    await press('z', { ctrlKey: true });
    expect(messages.messages()).toHaveLength(0);
    expect(document.activeElement).toBe(before);

    messages.worked('first');
    await fixture.whenStable();
    await press('F8');
    messages.worked('second');
    await fixture.whenStable();
    expect(document.activeElement).toBe(before);
  });
});
