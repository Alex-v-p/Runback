import { TestBed } from '@angular/core/testing';

import { CodeField } from './code-field';
import { resetCodeProblem } from './password-rules';

async function field(kind: 'setup' | 'reset') {
  const fixture = TestBed.createComponent(CodeField);

  fixture.componentRef.setInput('label', 'Code');
  fixture.componentRef.setInput('kind', kind);
  await fixture.whenStable();

  const input = (fixture.nativeElement as HTMLElement).querySelector('input')!;

  const type = (text: string, cursor = text.length) => {
    input.value = text;
    input.setSelectionRange(cursor, cursor);
    input.dispatchEvent(new Event('input'));
  };

  return { fixture, input, type };
}

describe('CodeField', () => {
  it('shows a reset code in four groups, small letters and spaces included', async () => {
    const { fixture, type } = await field('reset');

    type('abcd efgh-23');

    expect(fixture.componentInstance.value()).toBe('ABCD-EFGH-23');
  });

  it('keeps the cursor behind the sign that was typed in the middle', async () => {
    const { input, type } = await field('reset');

    // An "X" typed after the fifth sign of ABCD-EFGH.
    type('ABCD-EXFGH', 7);

    expect(input.value).toBe('ABCD-EXFG-H');
    expect(input.selectionStart).toBe(7);
  });

  it('leaves a setup code as typed', async () => {
    const { fixture, type } = await field('setup');

    type(' Ridge-4417 lamp ');

    expect(fixture.componentInstance.value()).toBe(' Ridge-4417 lamp ');
  });

  it('counts a reset code without spaces and dashes', () => {
    expect(resetCodeProblem('ABCD-EF')).toContain('This has 6');
    expect(resetCodeProblem('abcd efgh jklm npqr')).toBe('');
  });
});
