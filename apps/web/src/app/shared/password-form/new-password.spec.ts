import { createNewPassword } from './new-password';
import { passwordLength } from './password-rules';

describe('the two new password fields', () => {
  it('shows nothing while typing, and judges a field when it is left unless it is empty', () => {
    const fields = createNewPassword();

    fields.typePassword('short');
    expect(fields.passwordError()).toBe('');

    fields.leavePassword();
    fields.leaveAgain();

    expect(fields.passwordError()).toContain('This has 5');
    expect(fields.againError()).toBe('');
  });

  it('takes a text away as soon as the field is right', () => {
    const fields = createNewPassword();

    fields.typePassword('short');
    fields.leavePassword();
    fields.typePassword('');
    expect(fields.passwordError()).not.toBe('');

    fields.typePassword('long enough to do');

    expect(fields.passwordError()).toBe('');
  });

  it('names the first wrong field at a press, also when both are empty', () => {
    const fields = createNewPassword();

    expect(fields.check()).toBe('password');

    fields.typePassword('x'.repeat(201));
    expect(fields.check()).toBe('password');

    fields.typePassword('long enough to do');
    fields.typeAgain('long enough to go');
    expect(fields.check()).toBe('again');

    fields.typeAgain('long enough to do');
    expect(fields.check()).toBeNull();
  });

  it('looks at the second field again when the first one changes afterwards', () => {
    const fields = createNewPassword();

    fields.typePassword('long enough to do');
    fields.typeAgain('long enough to do');
    fields.leaveAgain();

    fields.typePassword('long enough to go');
    expect(fields.againError()).toBe('');

    fields.leavePassword();

    expect(fields.againError()).not.toBe('');
  });

  it('keeps a refusal of the server until the field changes', () => {
    const fields = createNewPassword();

    fields.typePassword('long enough to do');
    fields.refusePassword('This is already your password.');
    fields.typePassword('long enough to do, changed');

    expect(fields.passwordError()).toBe('');
  });

  it('counts an emoji and both ways of writing an accent as one sign each', () => {
    expect(passwordLength('e\u0301\u{1F600}')).toBe(2);
    expect(passwordLength('\u00E9\u{1F600}')).toBe(2);
  });
});
