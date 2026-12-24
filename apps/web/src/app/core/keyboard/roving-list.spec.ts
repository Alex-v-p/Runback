import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { RovingList } from './roving-list';

@Component({
  imports: [RovingList],
  template: `
    <ul appRovingList>
      @for (name of ['a', 'b', 'c']; track name) {
        <li data-roving-item>
          <a href="#" data-roving [id]="name">{{ name }}</a>
          <a href="#" class="part">folder</a>
        </li>
      }
    </ul>
  `,
})
class Host {}

@Component({
  imports: [RovingList],
  template: `
    <ul appRovingList>
      @for (name of ['a', 'b']; track name) {
        <li data-roving-item>
          <a data-roving tabindex="0">{{ name }}</a>
        </li>
      }
    </ul>
  `,
})
class Selecting {}

describe('RovingList', () => {
  it('counts a main control without an address, as a card has while selecting', async () => {
    const fixture = TestBed.createComponent(Selecting);

    document.body.append(fixture.nativeElement);
    await fixture.whenStable();

    const links = [...(fixture.nativeElement as HTMLElement).querySelectorAll('a')];

    expect(links.map((link) => link.tabIndex)).toEqual([0, -1]);
    fixture.nativeElement.remove();
  });

  it('is one Tab stop on the item used last, with its parts', async () => {
    const fixture = TestBed.createComponent(Host);
    const element = fixture.nativeElement as HTMLElement;

    document.body.append(element);
    await fixture.whenStable();

    const stops = () =>
      [...element.querySelectorAll<HTMLElement>('a')].map((link) => (link.tabIndex === 0 ? 1 : 0));

    expect(stops()).toEqual([1, 1, 0, 0, 0, 0]);

    element.querySelector<HTMLElement>('#a')?.focus();
    element
      .querySelector('#a')
      ?.dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true }));

    expect(document.activeElement?.id).toBe('c');
    expect(stops()).toEqual([0, 0, 0, 0, 1, 1]);
    element.remove();
  });
});
