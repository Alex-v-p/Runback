import { TestBed } from '@angular/core/testing';

import { Field } from './field';

describe('Field', () => {
  it('says how long too long a name is, on the field, and keeps everything typed', async () => {
    const fixture = TestBed.createComponent(Field);
    const long = 'a'.repeat(201);

    fixture.componentRef.setInput('label', 'Name');
    fixture.componentRef.setInput('limit', 'name');
    fixture.componentRef.setInput('value', long);
    await fixture.whenStable();

    const input = fixture.nativeElement.querySelector('input') as HTMLInputElement;
    const error = fixture.nativeElement.querySelector(`#${input.getAttribute('aria-describedby')}`);

    expect(input.value).toBe(long);
    expect(input.getAttribute('aria-invalid')).toBe('true');
    expect(error.textContent).toContain('201');
  });

  it('reads out that the limit is passed once, not at every letter', async () => {
    const fixture = TestBed.createComponent(Field);
    const element = fixture.nativeElement as HTMLElement;
    const spoken = () =>
      [...element.querySelectorAll('[role="alert"]')].map((each) => each.textContent?.trim());

    fixture.componentRef.setInput('label', 'Name');
    fixture.componentRef.setInput('limit', 'name');
    fixture.componentRef.setInput('value', 'a'.repeat(201));
    await fixture.whenStable();

    const first = spoken();

    fixture.componentRef.setInput('value', 'a'.repeat(202));
    await fixture.whenStable();

    expect(first.join('')).toContain('201');
    expect(spoken()).toEqual(first);
  });

  it('grows with its text up to the given height', async () => {
    const fixture = TestBed.createComponent(Field);
    const height = (scrollHeight: number) =>
      vi.spyOn(HTMLTextAreaElement.prototype, 'scrollHeight', 'get').mockReturnValue(scrollHeight);
    const textarea = () => fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;

    height(120);
    fixture.componentRef.setInput('label', 'Note');
    fixture.componentRef.setInput('lines', 3);
    fixture.componentRef.setInput('growTo', 400);
    fixture.componentRef.setInput('value', 'a');
    await fixture.whenStable();

    expect(textarea().style.height).toBe('120px');

    height(900);
    fixture.componentRef.setInput('value', 'b');
    await fixture.whenStable();

    expect(textarea().style.height).toBe('400px');
  });
});
