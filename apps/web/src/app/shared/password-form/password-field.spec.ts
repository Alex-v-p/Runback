import { TestBed } from '@angular/core/testing';

import { PasswordField } from './password-field';

async function field() {
  const fixture = TestBed.createComponent(PasswordField);

  fixture.componentRef.setInput('label', 'New password');
  fixture.componentRef.setInput('spoken', 'the new password');
  fixture.componentRef.setInput('autocomplete', 'new-password');
  await fixture.whenStable();

  const element = fixture.nativeElement as HTMLElement;
  const input = element.querySelector('input')!;
  const button = element.querySelector('button')!;

  return { fixture, element, input, button };
}

describe('PasswordField', () => {
  it('keeps the value out of every attribute, also when it is shown', async () => {
    const { fixture, element, input, button } = await field();

    input.value = 'a made up secret';
    input.dispatchEvent(new Event('input'));
    button.click();
    await fixture.whenStable();

    expect(fixture.componentInstance.value()).toBe('a made up secret');
    expect(input.type).toBe('text');
    expect(element.innerHTML).not.toContain('a made up secret');
  });

  it('keeps its field and text while it is being sent', async () => {
    const { fixture, element, input } = await field();

    fixture.componentRef.setInput('value', 'a made up secret');
    fixture.componentRef.setInput('waiting', true);
    await fixture.whenStable();

    expect(element.querySelector('input')).toBe(input);
    expect(input.readOnly).toBe(true);
    expect(input.value).toBe('a made up secret');
    expect(input.getAttribute('autocomplete')).toBe('new-password');
  });

  it('is left when the cursor goes elsewhere, not to its own Show button', async () => {
    const { fixture, input, button } = await field();
    let left = 0;

    fixture.componentInstance.left.subscribe(() => (left += 1));

    input.dispatchEvent(new FocusEvent('focusout', { bubbles: true, relatedTarget: button }));
    expect(left).toBe(0);

    input.dispatchEvent(new FocusEvent('focusout', { bubbles: true }));
    expect(left).toBe(1);
  });

  it('hides a shown password at the press, also when nothing is sent', async () => {
    const { fixture, element, input, button } = await field();
    const form = document.createElement('form');

    document.body.append(form);
    form.append(element);
    button.click();
    await fixture.whenStable();

    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await fixture.whenStable();

    expect(input.type).toBe('password');

    form.remove();
  });

  it('hides a shown password once it is being sent', async () => {
    const { fixture, input, button } = await field();

    button.click();
    await fixture.whenStable();
    fixture.componentRef.setInput('waiting', true);
    await fixture.whenStable();

    expect(input.type).toBe('password');
  });

  it('tells a screen reader of an error once, not at every key that changes its number', async () => {
    const { fixture, element } = await field();
    const said = () => element.querySelector('[role="alert"]')!.textContent!.trim();

    fixture.componentRef.setInput('error', 'Use at least 12 characters. This has 5.');
    await fixture.whenStable();
    fixture.componentRef.setInput('error', 'Use at least 12 characters. This has 6.');
    await fixture.whenStable();

    expect(said()).toContain('This has 5');

    fixture.componentRef.setInput('error', '');
    await fixture.whenStable();

    expect(said()).toBe('');
  });
});
