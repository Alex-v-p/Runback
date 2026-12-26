import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import type { ActivityQuery } from '../../../../core/addresses/addresses';
import { WindowSize } from '../../../../core/navigation/window-size';
import { ActivityFilters } from './activity-filters';

describe('ActivityFilters', () => {
  afterEach(() => vi.useRealTimers());

  async function shown(query: ActivityQuery, isPhone = false) {
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: WindowSize, useValue: { phone: signal(isPhone), wide: signal(!isPhone) } },
      ],
    });

    const fixture = TestBed.createComponent(ActivityFilters);
    const element = fixture.nativeElement as HTMLElement;
    const changed = vi.fn();
    const button = (words: string) =>
      [...element.querySelectorAll('button')].find(
        (each) => each.textContent?.trim() === words || each.getAttribute('aria-label') === words,
      )!;

    fixture.componentInstance.changed.subscribe(changed);
    fixture.componentRef.setInput('query', query);
    document.body.append(element);
    await fixture.whenStable();

    return { fixture, element, changed, button };
  }

  afterEach(() => (document.body.innerHTML = ''));

  it('switches You on and off with one press', async () => {
    const { changed, button } = await shown({});

    button('You').click();

    expect(changed).toHaveBeenCalledWith({ patch: { who: 'you' }, replace: false });
  });

  it('keeps the menu open while kinds are ticked, in the order of the menu', async () => {
    const { fixture, changed, button, element } = await shown({ kind: ['searches'] });

    button('Saved searches').click();
    await fixture.whenStable();
    button('Games').click();
    await fixture.whenStable();

    expect(changed).toHaveBeenCalledWith({
      patch: { kind: ['games', 'searches'] },
      replace: false,
    });
    expect(element.querySelector('[role="dialog"]')).not.toBeNull();
  });

  it('puts the focus in a menu that opens', async () => {
    const { fixture, button } = await shown({ kind: ['searches'] });

    button('Saved searches').click();
    await fixture.whenStable();

    expect(document.activeElement?.getAttribute('aria-checked')).toBe('true');
  });

  it('takes only its own choice off with the cross', async () => {
    const { changed, button } = await shown({ when: '7d', who: 'runback' });

    button('Remove filter: Last 7 days').click();

    expect(changed).toHaveBeenCalledWith({ patch: { when: undefined }, replace: false });
  });

  it('searches from two letters, a moment after the last key', async () => {
    const { changed, element } = await shown({});
    const field = element.querySelector('input')!;
    const type = (text: string) => {
      field.value = text;
      field.dispatchEvent(new Event('input'));
    };

    vi.useFakeTimers();
    type('w');
    vi.advanceTimersByTime(1000);
    expect(changed).not.toHaveBeenCalled();

    type('wa');
    vi.advanceTimersByTime(300);
    expect(changed).toHaveBeenCalledWith({ patch: { q: 'wa' }, replace: true });
  });

  it('applies nothing on the phone until the button of the sheet, and counts first', async () => {
    const { fixture, changed, button, element } = await shown({ result: ['failed'] }, true);
    const http = TestBed.inject(HttpTestingController);

    button('Filters, 1').click();
    await fixture.whenStable();
    http.expectOne((request) => request.url === '/api/activity').flush({ items: [], total: 3 });
    await fixture.whenStable();

    button('Runback').click();
    await fixture.whenStable();

    const counted = http.expectOne((request) => request.url === '/api/activity');

    expect(counted.request.params.get('actor')).toBe('app');
    expect(changed).not.toHaveBeenCalled();
    counted.flush({ items: [], total: 2 });
    await fixture.whenStable();

    [...element.querySelectorAll('button')]
      .find((each) => each.textContent?.trim() === 'Show 2 entries')!
      .click();

    expect(changed).toHaveBeenCalledWith({
      patch: expect.objectContaining({ who: 'runback', result: ['failed'] }),
      replace: false,
    });
  });
});
