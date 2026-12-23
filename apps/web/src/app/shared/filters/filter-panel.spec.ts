import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { WindowSize } from '../../core/navigation/window-size';
import { FilterPanel } from './filter-panel';
import { ListFilters, NO_FILTERS } from './list-filters';

describe('FilterPanel', () => {
  async function panel(phone: boolean) {
    TestBed.configureTestingModule({
      providers: [
        { provide: WindowSize, useValue: { phone: signal(phone), wide: signal(!phone) } },
      ],
    });

    const fixture = TestBed.createComponent(FilterPanel);
    const applied: ListFilters[] = [];

    fixture.componentRef.setInput('value', NO_FILTERS);
    fixture.componentRef.setInput('groups', {
      games: [],
      years: ['2024'],
      sources: [],
      hasVideos: true,
      hasPictures: true,
    });
    fixture.componentInstance.changed.subscribe((value) => applied.push(value));
    await fixture.whenStable();

    const press = async (words: string) => {
      const buttons = [...fixture.nativeElement.querySelectorAll('button')] as HTMLElement[];

      buttons.find((button) => button.textContent?.trim() === words)?.click();
      await fixture.whenStable();
    };

    return { applied, press };
  }

  it('applies each choice at once on desktop', async () => {
    const { applied, press } = await panel(false);

    await press('2024');

    expect(applied).toEqual([{ ...NO_FILTERS, year: ['2024'] }]);
  });

  it('applies with its button on the phone', async () => {
    const { applied, press } = await panel(true);

    await press('2024');
    expect(applied).toEqual([]);

    await press('Show results');
    expect(applied).toEqual([{ ...NO_FILTERS, year: ['2024'] }]);
  });
});
