import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { WindowSize } from '../../core/navigation/window-size';
import { FilterBar } from './filter-bar';
import { ListFilters, NO_FILTERS } from './list-filters';

describe('FilterBar', () => {
  afterEach(() => (document.body.innerHTML = ''));

  async function bar(value: ListFilters, phone = false) {
    TestBed.configureTestingModule({
      providers: [
        { provide: WindowSize, useValue: { phone: signal(phone), wide: signal(!phone) } },
      ],
    });

    const fixture = TestBed.createComponent(FilterBar);
    const element = fixture.nativeElement as HTMLElement;
    const changes: ListFilters[] = [];

    document.body.append(element);
    fixture.componentRef.setInput('value', value);

    const bringGroups = () =>
      fixture.componentRef.setInput('groups', {
        games: [],
        years: ['2024', '2025'],
        sources: [],
        hasVideos: true,
        hasPictures: true,
      });

    bringGroups();
    fixture.componentInstance.changed.subscribe((next) => {
      changes.push(next);
      fixture.componentRef.setInput('value', next);
    });
    await fixture.whenStable();

    const button = (name: string) =>
      [...element.querySelectorAll('button')].find(
        (each) => (each.getAttribute('aria-label') ?? each.textContent?.trim()) === name,
      )!;
    const press = async (name: string) => {
      button(name).focus();
      button(name).click();
      await fixture.whenStable();
    };
    const focused = () => document.activeElement?.textContent?.trim();

    return { fixture, element, changes, press, focused, bringGroups };
  }

  it('takes out of the address what it can’t ask for', async () => {
    const { changes } = await bar({ ...NO_FILTERS, state: ['damaged'] });

    expect(changes).toEqual([NO_FILTERS]);
  });

  it('keeps the focus when a chip or all of them go', async () => {
    const { press, focused } = await bar({ ...NO_FILTERS, year: ['2024', '2025'] });

    await press('Remove filter: 2024');
    expect(focused()).toBe('2025');

    await press('Remove filter: 2025');
    expect(focused()).toBe('Filters');
  });

  it('keeps what is chosen in the sheet when the groups are looked up again', async () => {
    const { fixture, element, changes, press, bringGroups } = await bar(NO_FILTERS, true);

    await press('Filters');
    await press('2024');
    bringGroups();
    await fixture.whenStable();
    element.querySelector<HTMLElement>('[data-show]')!.click();

    expect(changes).toEqual([{ ...NO_FILTERS, year: ['2024'] }]);
  });

  it('changes nothing when the sheet is closed with the same choices', async () => {
    const { element, changes, press } = await bar({ ...NO_FILTERS, year: ['2024'] }, true);

    await press('Filters, 1');
    element.querySelector<HTMLElement>('[data-show]')!.click();

    expect(changes).toEqual([]);
  });

  it('keeps the focus after Clear all and after closing the panel', async () => {
    const { fixture, press, focused } = await bar({ ...NO_FILTERS, year: ['2024'] });

    await press('Clear all');
    expect(focused()).toBe('Filters');

    await press('Filters');
    document.activeElement!.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }),
    );
    await fixture.whenStable();

    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(focused()).toBe('Filters');
  });
});
