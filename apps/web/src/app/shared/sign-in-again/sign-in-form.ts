/** The sending of the one password, for the page Sign in and the dialog Sign in again. */

import { Signal, computed, inject, signal } from '@angular/core';

import { ApiClient } from '../../core/api/api-client';
import {
  FORM_LINES,
  FormLineContent,
  FormOutcome,
  FormRequest,
  createFormRequest,
  reportOf,
  sharedLine,
} from '../password-form/form-request';
import { MISSING } from '../password-form/password-rules';

const WRONG_PASSWORD = 'That password isn’t right. Try again.';

const UNREACHABLE =
  'Runback can’t be reached. Your password wasn’t checked. Try again in a moment.';

// ASSUMPTION(A-16): no board has words for a sign-in that Runback itself fails at.
const FAILED = 'Runback couldn’t check your password. Try again in a moment.';

/** The password field on screen. */
export interface PasswordControl {
  focus(): void;
  select(): void;
}

export interface SignInForm {
  readonly password: Signal<string>;

  /** At the field. */
  readonly error: Signal<string>;

  /** Above the button. */
  readonly line: Signal<FormLineContent | null>;

  readonly request: FormRequest<unknown>;

  type(password: string): void;

  press(): void;

  /** The field that takes the cursor after a mistake and after a pause. */
  attach(control: PasswordControl): void;

  /** Drops what was typed, for a dialog that is closed. A pause goes on. */
  forget(): void;
}

/** Needs an injection context. `signedIn` runs once the server has let this browser in. */
export function createSignInForm(signedIn: () => void): SignInForm {
  const api = inject(ApiClient);

  const password = signal('');
  const missing = signal('');

  let control: PasswordControl | null = null;

  const request = createFormRequest<unknown>({
    send: (context) => api.post('/auth/sign-in', { password: password() }, context),
    savesNothing: () => [password()],
    busy: 'Signing in…',
    empty: () => password.set(''),
    tell: (outcome) => {
      if (outcome.kind === 'saved') {
        signedIn();
      } else if (isWrongPassword(outcome)) {
        // Typing then replaces it.
        control?.select();
      }
    },
    pause: {
      limit: 'signIn',
      started: () => password.set(''),
      ended: () => control?.focus(),
    },
  });

  const error = computed(() => {
    const outcome = request.outcome();

    return missing() || (outcome && isWrongPassword(outcome) ? WRONG_PASSWORD : '');
  });

  const line = computed<FormLineContent | null>(() => {
    const outcome = request.outcome();

    if (!outcome) {
      return null;
    }

    if (outcome.kind === 'refused' && !isWrongPassword(outcome)) {
      return { text: FAILED, problem: reportOf(FAILED, outcome.error) };
    }

    if (outcome.kind === 'paused' && outcome.seconds === null) {
      return { text: FORM_LINES.pausedUntimed, problem: null };
    }

    const text = sharedLine(outcome, UNREACHABLE);

    return text ? { text, problem: null } : null;
  });

  return {
    password: password.asReadonly(),
    error,
    line,
    request,

    type(value) {
      password.set(value);
      missing.set('');

      // What only the server can judge goes at the first change.
      const outcome = request.outcome();

      if (outcome && isWrongPassword(outcome)) {
        request.clearOutcome();
      }
    },

    press() {
      request.clearOutcome();

      if (password() === '') {
        missing.set(MISSING.password);
        control?.focus();
      } else {
        request.submit();
      }
    },

    attach(field) {
      control = field;
    },

    forget() {
      password.set('');
      missing.set('');
      request.forget();
    },
  };
}

function isWrongPassword(outcome: FormOutcome<unknown>): boolean {
  // A password too long for the server to read at all is a wrong one too: the only field sent.
  const codes = ['sign_in_failed', 'validation_failed', 'content_too_large'];

  return outcome.kind === 'refused' && codes.includes(outcome.code);
}
