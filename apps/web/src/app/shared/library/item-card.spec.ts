import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { addresses } from '../../core/addresses/addresses';
import { Menus } from '../layers/menus';
import { ItemCard } from './item-card';

describe('ItemCard', () => {
  async function render() {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });

    const fixture = TestBed.createComponent(ItemCard);

    fixture.componentRef.setInput('words', { title: 'Session 10.mp4', lines: [] });
    fixture.componentRef.setInput('picture', { src: '/still.jpg', kind: 'video' });
    fixture.componentRef.setInput('link', addresses.home());
    fixture.componentRef.setInput('menu', [{ id: 'open', label: 'Open' }]);
    await fixture.whenStable();

    return { fixture, element: fixture.nativeElement as HTMLElement };
  }

  it('opens its menu from the three dots and on right-click', async () => {
    const { element } = await render();
    const menus = TestBed.inject(Menus);

    element.querySelector<HTMLButtonElement>('button[aria-haspopup]')?.click();
    expect(menus.current()?.title).toBe('Session 10.mp4');
    menus.close();

    element
      .querySelector('a[data-roving]')
      ?.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
    expect(menus.current()?.anchor).toBe(element.querySelector('a[data-roving]'));
  });

  it('keeps an empty frame when the picture cannot be loaded', async () => {
    const { fixture, element } = await render();

    element.querySelector('img')?.dispatchEvent(new Event('error'));
    await fixture.whenStable();

    expect(element.querySelector('img')).toBeNull();
  });
});
