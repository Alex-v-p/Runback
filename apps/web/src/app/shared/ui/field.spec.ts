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
});
