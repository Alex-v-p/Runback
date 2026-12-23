import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { Selecting } from '../../core/navigation/selecting';
import { MOST_AT_ONCE, SelectableItem, createSelection } from './selection';

const items = (count: number): SelectableItem[] =>
  Array.from({ length: count }, (_, index) => ({ id: `item-${index}`, kind: 'video' }));

@Component({ template: '' })
class Host {
  readonly items = signal(items(5));

  readonly selection = createSelection({ items: this.items });
}

describe('createSelection', () => {
  function host() {
    return TestBed.createComponent(Host);
  }

  const press = (key: string, more: KeyboardEventInit = {}) =>
    document.body.dispatchEvent(
      new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...more }),
    );

  it('ticks with Ctrl A, ends with Esc and tells the frame', () => {
    const { selection, items: list } = host().componentInstance;

    selection.start(list()[1]);
    expect(selection.all()).toBe('mixed');
    expect(TestBed.inject(Selecting).active()).toBe(true);

    press('a', { ctrlKey: true });
    expect(selection.ticked().length).toBe(5);
    expect(selection.all()).toBe(true);

    press('Escape');
    expect(selection.active()).toBe(false);
    expect(selection.ticked()).toEqual([]);
    expect(TestBed.inject(Selecting).active()).toBe(false);
  });

  it('extends from the last tick', () => {
    const { selection, items: list } = host().componentInstance;

    selection.toggle(list()[3]);
    selection.extendTo(list()[1]);

    expect(selection.ticked().map((item) => item.id)).toEqual(['item-3', 'item-1', 'item-2']);
  });

  it('stops at the most at once, keeping what was ticked', () => {
    const fixture = host();
    const { selection, items: list } = fixture.componentInstance;

    list.set(items(MOST_AT_ONCE + 20));
    selection.start(list()[MOST_AT_ONCE + 10]);

    expect(selection.allLabel()).toBe('Select the first 500');

    selection.selectAll();

    expect(selection.ticked().length).toBe(MOST_AT_ONCE);
    expect(selection.isTicked(`item-${MOST_AT_ONCE + 10}`)).toBe(true);

    selection.toggle(list()[MOST_AT_ONCE + 1]);

    expect(selection.isTicked(`item-${MOST_AT_ONCE + 1}`)).toBe(false);
    expect(selection.tooMany()).toBe(true);
  });

  it('drops what a filter took out of the list', () => {
    const { selection, items: list } = host().componentInstance;

    selection.selectAll();
    selection.retain(new Set([list()[0].id]));

    expect(selection.ticked().length).toBe(1);
  });

  it('ends when the page is left', () => {
    const fixture = host();

    fixture.componentInstance.selection.start();
    fixture.destroy();

    expect(TestBed.inject(Selecting).active()).toBe(false);
  });
});
