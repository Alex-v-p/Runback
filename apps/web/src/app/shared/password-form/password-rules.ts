/** When a password or a code is not complete, in the words of board A1. */

const MIN_PASSWORD_LENGTH = 12;

const MAX_PASSWORD_LENGTH = 200;

const RESET_CODE_LENGTH = 16;

export const MISSING = {
  password: 'Fill in your password.',
  setupCode: 'Fill in the setup code.',
  resetCode: 'Fill in the code.',
} as const;

export const PASSWORDS_DIFFER = 'The two passwords aren’t the same.';

/** As the server counts: code points of the NFC form, so a phone and a computer agree. */
export function passwordLength(password: string): number {
  return Array.from(password.normalize('NFC')).length;
}

/** Empty when the text can be a new password. */
export function newPasswordProblem(password: string): string {
  if (password === '') {
    return MISSING.password;
  }

  const length = passwordLength(password);

  if (length < MIN_PASSWORD_LENGTH) {
    return `Use at least ${MIN_PASSWORD_LENGTH} characters. This has ${length}.`;
  }

  if (length > MAX_PASSWORD_LENGTH) {
    return `Use at most ${MAX_PASSWORD_LENGTH} characters. This has ${length}.`;
  }

  return '';
}

export function repeatProblem(password: string, again: string): string {
  if (again === '') {
    return MISSING.password;
  }

  return password.normalize('NFC') === again.normalize('NFC') ? '' : PASSWORDS_DIFFER;
}

/** The setup code must be exact; only spaces around it are dropped before it is sent. */
export function setupCodeProblem(code: string): string {
  return code.trim() === '' ? MISSING.setupCode : '';
}

/** What is sent and counted: without spaces and dashes, in capitals. */
export function resetCodeCharacters(code: string): string {
  return code.replace(/[\s-]/g, '').toUpperCase();
}

/** In four groups of four, as the server shows it. */
export function groupResetCode(code: string): string {
  return (
    resetCodeCharacters(code)
      .match(/.{1,4}/g)
      ?.join('-') ?? ''
  );
}

export function resetCodeProblem(code: string): string {
  const length = Array.from(resetCodeCharacters(code)).length;

  if (length === 0) {
    return MISSING.resetCode;
  }

  return length === RESET_CODE_LENGTH
    ? ''
    : `A code has ${RESET_CODE_LENGTH} letters and numbers. This has ${length}.`;
}
