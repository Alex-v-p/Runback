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

    const type = (index: number, value: string, then: 'input' | 'blur' = 'input') => {
      const field = fixture.nativeElement.querySelectorAll('input[type="date"]')[index];

      field.value = value;
      field.dispatchEvent(new Event('input'));

      if (then === 'blur') {
        field.dispatchEvent(new Event('blur'));
      }
    };

    const fields = () => fixture.nativeElement.querySelectorAll('input[type="date"]').length;

    return { fixture, applied, press, type, fields };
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

  it('takes a date once it is whole, after a pause, and keeps the fields when emptied', async () => {
    const { fixture, applied, press, type, fields } = await panel(false);

    await press('Between two dates…');
    vi.useFakeTimers();

    type(0, '0202-03-01');
    vi.advanceTimersByTime(2_000);
    expect(applied).toEqual([]);

    type(0, '2023-03-01');
    expect(applied).toEqual([]);
    vi.advanceTimersByTime(2_000);
    expect(applied.at(-1)?.from).toBe('2023-03-01');

    fixture.componentRef.setInput('value', applied.at(-1));
    type(0, '');
    vi.advanceTimersByTime(2_000);
    expect(applied).toHaveLength(1);

    type(0, '', 'blur');
    fixture.componentRef.setInput('value', applied.at(-1));
    vi.useRealTimers();
    await fixture.whenStable();

    expect(applied.at(-1)?.from).toBeNull();
    expect(fields()).toBe(2);
  });
});
