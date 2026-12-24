import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { addresses } from '../../core/addresses/addresses';
import { Menus } from '../layers/menus';
import { ItemCard } from './item-card';

describe('ItemCard', () => {
  async function render() {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });

    const fixture = TestBed.createComponent(ItemCard);

    fixture.componentRef.setInput('itemId', 'r10');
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

  it('ticks on a press anywhere while selecting, with no links or menu', async () => {
    const { fixture, element } = await render();
    const toggled: boolean[] = [];

    fixture.componentInstance.toggled.subscribe((shift) => toggled.push(shift));
    fixture.componentRef.setInput('selecting', true);
    await fixture.whenStable();

    const title = element.querySelector<HTMLElement>('a[data-roving]')!;
    const menu = new MouseEvent('contextmenu', { bubbles: true, cancelable: true });

    title.click();
    title.dispatchEvent(new MouseEvent('click', { bubbles: true, shiftKey: true }));
    title.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', cancelable: true }));
    // Held down.
    title.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', repeat: true }));
    title.dispatchEvent(menu);

    expect(toggled).toEqual([false, true, false]);
    expect(menu.defaultPrevented).toBe(true);
    expect(TestBed.inject(Menus).current()).toBeFalsy();
    expect(element.querySelector('a[href]')).toBeNull();
    expect(element.querySelector('button[aria-haspopup]')).toBeNull();
    expect(title.getAttribute('aria-checked')).toBe('false');
  });

  it('tells a screen reader the state, length and watched share by the title', async () => {
    const { fixture, element } = await render();

    fixture.componentRef.setInput('state', 'hidden');
    fixture.componentRef.setInput('picture', {
      src: '',
      kind: 'video',
      plate: '2:06:42',
      watched: 0.43,
    });
    await fixture.whenStable();

    const title = element.querySelector('a[data-roving]')!;
    const facts = element.querySelector(`#${title.getAttribute('aria-describedby')}`)!;

    expect(facts.textContent).toContain('Hidden by you');
    expect(facts.textContent).toContain('2:06:42');
    expect(facts.textContent).toContain('43');
  });

  it('keeps an empty frame when the picture cannot be loaded', async () => {
    const { fixture, element } = await render();

    element.querySelector('img')?.dispatchEvent(new Event('error'));
    await fixture.whenStable();

    expect(element.querySelector('img')).toBeNull();
  });
});
