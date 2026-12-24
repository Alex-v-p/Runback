import { Signal, signal } from '@angular/core';

import { newPasswordProblem, repeatProblem } from './password-rules';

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
}

/**
 * Nothing turns red while typing: a field is judged when it is left or the button is pressed, and
 * the text goes as soon as it is right (criterion 4).
 */
export function createNewPassword(): NewPassword {
  const password = signal('');
  const again = signal('');
  const passwordError = signal('');
  const againError = signal('');

  let againWasJudged = false;

  /** A shown text follows the typing, and an emptied field keeps it until something is typed. */
  const follow = (error: typeof passwordError, value: string, problem: () => string) => {
    if (error() && value !== '') {
      error.set(problem());
    }
  };

  const followAgain = () =>
    follow(againError, again(), () => repeatProblem(password(), again()));

  const judgeAgain = () => {
    if (again() !== '') {
      againWasJudged = true;
      againError.set(repeatProblem(password(), again()));
    }
  };

  return {
    password: password.asReadonly(),
    again: again.asReadonly(),
    passwordError: passwordError.asReadonly(),
    againError: againError.asReadonly(),

    typePassword(value) {
      password.set(value);
      follow(passwordError, value, () => newPasswordProblem(value));
      followAgain();
    },

    typeAgain(value) {
      again.set(value);
      followAgain();
    },

    leavePassword() {
      if (password() !== '') {
        passwordError.set(newPasswordProblem(password()));
      }

      if (againWasJudged) {
        judgeAgain();
      }
    },

    leaveAgain: judgeAgain,

    check() {
      againWasJudged = true;
      passwordError.set(newPasswordProblem(password()));
      againError.set(repeatProblem(password(), again()));

      if (passwordError()) {
        return 'password';
      }

      return againError() ? 'again' : null;
    },

    refusePassword(text) {
      passwordError.set(text);
    },
  };
}
