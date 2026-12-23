import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { Dialog } from './dialog';

@Component({
  imports: [Dialog],
  template: `
    <button type="button" id="opener">Open</button>

    @if (open()) {
      <app-dialog
        heading="Rename game"
        [dirty]="dirty()"
        [busy]="busy()"
        (closed)="open.set(false)"
      >
        <input />
      </app-dialog>
    }
  `,
})
class Host {
  readonly open = signal(false);
  readonly dirty = signal(false);
  readonly busy = signal(false);
}

describe('Dialog', () => {
  async function opened() {
    const fixture = TestBed.createComponent(Host);
    const element = fixture.nativeElement as HTMLElement;

    document.body.append(element);
    element.querySelector<HTMLButtonElement>('#opener')?.focus();
    fixture.componentInstance.open.set(true);
    await fixture.whenStable();

    const escape = async () => {
      element
        .querySelector('dialog')
        ?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }));
      await fixture.whenStable();
    };

    return { fixture, element, escape };
  }

  afterEach(() => (document.body.innerHTML = ''));

  it('starts in the first field and gives the focus back to what opened it', async () => {
    const { fixture, element, escape } = await opened();

    expect(document.activeElement).toBe(element.querySelector('input'));

    await escape();
    await fixture.whenStable();

    expect(element.querySelector('dialog')).toBeNull();
    expect(document.activeElement).toBe(element.querySelector('#opener'));
  });

  it('asks before it throws typed text away, and keeps the text when editing goes on', async () => {
    const { fixture, element, escape } = await opened();
    const field = element.querySelector('input') as HTMLInputElement;

    field.value = 'typed';
    fixture.componentInstance.dirty.set(true);
    await fixture.whenStable();
    await escape();

    expect(fixture.componentInstance.open()).toBe(true);
    expect(element.querySelector('[data-keep]')).not.toBeNull();

    await escape();

    expect(element.querySelector('[data-keep]')).toBeNull();
    expect(element.querySelector('input')?.value).toBe('typed');
  });

  it('cannot be closed while it saves', async () => {
    const { fixture, escape } = await opened();

    fixture.componentInstance.busy.set(true);
    await fixture.whenStable();
    await escape();

    expect(fixture.componentInstance.open()).toBe(true);
  });
});
