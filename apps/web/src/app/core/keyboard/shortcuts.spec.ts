import { TestBed } from '@angular/core/testing';

import { Shortcuts } from './shortcuts';

describe('Shortcuts', () => {
  let shortcuts: Shortcuts;
  let ran: string[];

  const press = (key: string, more: KeyboardEventInit = {}, target: EventTarget = document.body) =>
    target.dispatchEvent(
      new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...more }),
    );

  beforeEach(() => {
    ran = [];
    shortcuts = TestBed.inject(Shortcuts);
    shortcuts.on('b', () => ran.push('b'));
    shortcuts.on('ctrl+k', () => ran.push('ctrl+k'));
    shortcuts.on('F8', () => ran.push('F8'));
  });

  it('runs no letter or sign while single keys are off, and everything else still', () => {
    shortcuts.setSingleKeys(false);
    press('b');
    press('B', { shiftKey: true });
    press('?', { shiftKey: true });
    press('k', { ctrlKey: true });
    press('F8');

    expect(ran).toEqual(['ctrl+k', 'F8']);
    expect(shortcuts.listOpen()).toBe(false);
  });

  it('leaves letters to a field', () => {
    const field = document.body.appendChild(document.createElement('input'));

    press('b', {}, field);
    press('b');
    field.remove();

    expect(ran).toEqual(['b']);
  });

  it('opens the list of keys with ?', () => {
    press('?', { shiftKey: true });

    expect(shortcuts.listOpen()).toBe(true);
  });

  it('gives a key back to the one before when the later one stops', () => {
    const stop = shortcuts.on('b', () => ran.push('panel'));

    press('b');
    stop();
    press('b');

    expect(ran).toEqual(['panel', 'b']);
  });

  it('runs once for a held key where asked, and every time elsewhere', () => {
    shortcuts.on('m', () => ran.push('m'), { oncePerPress: true });
    press('m');
    press('m', { repeat: true });
    press('b', { repeat: true });

    expect(ran).toEqual(['m', 'b']);
  });
});
