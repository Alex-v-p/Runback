import { TestBed } from '@angular/core/testing';

import { ChoiceRows } from './choice-rows';

describe('ChoiceRows', () => {
  it('moves with the arrows over the rows that can be chosen and never takes another', async () => {
    const fixture = TestBed.createComponent(ChoiceRows);

    fixture.componentRef.setInput('label', 'Copy');
    fixture.componentRef.setInput('rows', [
      { value: 'a', title: 'A' },
      { value: 'b', title: 'B', unavailable: true },
      { value: 'c', title: 'C' },
    ]);
    fixture.componentRef.setInput('chosen', ['a']);
    await fixture.whenStable();

    const rows = fixture.nativeElement.querySelectorAll('button') as NodeListOf<HTMLButtonElement>;

    rows[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown' }));
    await fixture.whenStable();

    expect(fixture.componentInstance.chosen()).toEqual(['c']);

    rows[1].click();

    expect(fixture.componentInstance.chosen()).toEqual(['c']);
    expect([...rows].map((row) => row.tabIndex)).toEqual([-1, -1, 0]);
  });

  it('stays reachable with Tab when the chosen row is no longer there', async () => {
    const fixture = TestBed.createComponent(ChoiceRows);

    fixture.componentRef.setInput('label', 'Game');
    fixture.componentRef.setInput('rows', [{ value: 'a', title: 'A' }]);
    fixture.componentRef.setInput('chosen', ['gone']);
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelector('button').tabIndex).toBe(0);
  });
});
