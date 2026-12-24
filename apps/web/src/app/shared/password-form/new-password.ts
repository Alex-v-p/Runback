import { Signal, computed, signal } from '@angular/core';

import { MISSING, newPasswordProblem, repeatProblem } from './password-rules';

export type NewPasswordField = 'password' | 'again';

/** The two fields "New password" and "New password again": their text and what is wrong. */
export interface NewPassword {
  readonly password: Signal<string>;
  readonly again: Signal<string>;
  readonly passwordError: Signal<string>;
  readonly againError: Signal<string>;

  typePassword(value: string): void;
  typeAgain(value: string): void;

  leavePassword(): void;
  leaveAgain(): void;

  /** At a press of the main button: the first wrong field, or null when both are right. */
  check(): NewPasswordField | null;

  /** A refusal of the server at the first field, gone at the next change in it. */
  refusePassword(text: string): void;

  /** Both fields empty and nothing shown, once it is saved. */
  clear(): void;
}

/**
 * Nothing turns red while typing: a field is judged when it is left or the button is pressed, and
 * the text goes as soon as it is right (criterion 4).
 */
export function createNewPassword(): NewPassword {
  const password = signal('');
  const again = signal('');

  // What the page found itself, and what the server refused: the latter goes at any change and is
  // left alone by leaving the field.
  const ownError = signal('');
  const refusal = signal('');
  const againError = signal('');

  let againWasJudged = false;

  /** A shown text follows the typing. An emptied field keeps it until something is typed. */
  const follow = (error: typeof ownError, value: string, problem: () => string) => {
    if (!error() || value === '') {
      return;
    }

    // "Fill in" is answered by typing; whether it is long enough is judged when the field is left.
    error.set(error() === MISSING.password ? '' : problem());
  };

  const followAgain = () => follow(againError, again(), () => repeatProblem(password(), again()));

  const judgeAgain = () => {
    if (again() !== '') {
      againWasJudged = true;
      againError.set(repeatProblem(password(), again()));
    }
  };

  return {
    password: password.asReadonly(),
    again: again.asReadonly(),
    passwordError: computed(() => refusal() || ownError()),
    againError: againError.asReadonly(),

    typePassword(value) {
      password.set(value);
      refusal.set('');
      follow(ownError, value, () => newPasswordProblem(value));
      followAgain();
    },

    typeAgain(value) {
      again.set(value);
      followAgain();
    },

    leavePassword() {
      if (password() !== '') {
        ownError.set(newPasswordProblem(password()));
      }

      if (againWasJudged) {
        judgeAgain();
      }
    },

    leaveAgain: judgeAgain,

    check() {
      againWasJudged = true;
      refusal.set('');
      ownError.set(newPasswordProblem(password()));
      againError.set(repeatProblem(password(), again()));

      if (ownError()) {
        return 'password';
      }

      return againError() ? 'again' : null;
    },

    refusePassword(text) {
      refusal.set(text);
    },

    clear() {
      againWasJudged = false;
      password.set('');
      again.set('');
      ownError.set('');
      refusal.set('');
      againError.set('');
    },
  };
}
