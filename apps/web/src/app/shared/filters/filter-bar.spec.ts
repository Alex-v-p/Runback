import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { WindowSize } from '../../core/navigation/window-size';
import { FilterBar } from './filter-bar';
import { ListFilters, NO_FILTERS } from './list-filters';

describe('FilterBar', () => {
  afterEach(() => (document.body.innerHTML = ''));

  async function bar(value: ListFilters) {
    TestBed.configureTestingModule({
      providers: [{ provide: WindowSize, useValue: { phone: signal(false), wide: signal(true) } }],
    });

    const fixture = TestBed.createComponent(FilterBar);
    const element = fixture.nativeElement as HTMLElement;
    const changes: ListFilters[] = [];

    document.body.append(element);
    fixture.componentRef.setInput('value', value);
    fixture.componentRef.setInput('groups', {
      games: [],
      years: ['2024', '2025'],
      sources: [],
      hasVideos: true,
      hasPictures: true,
    });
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

    return { fixture, changes, press, focused };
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
