/** What Password reset says after a press that did not work (A4b). */

import {
  FormLineContent,
  FormOutcome,
  reportOf,
  sharedLine,
} from '../../../shared/password-form/form-request';

export const RESET_WORDS = {
  wrongCode:
    'This code doesn’t work. A code can be used once, within 15 minutes. Make a new one on your ' +
    'server.',
  wrongCodeAgain:
    'That code isn’t right. Check it, or make a new one on your server. A right code works at once.',
  notSaved: 'Your new password wasn’t saved. The same code still works.',
  // ASSUMPTION(A-16): the fields refuse these before sending, so no board has words for them.
  tooShort: 'Use at least 12 characters.',
  tooLong: 'Use at most 200 characters.',
  unreachable: 'Runback can’t be reached. Nothing was saved. Try again in a moment.',
  // For when the first answer can't be had any more (design-m1-later.md).
  mayHaveWorked:
    'This may have worked already. Try to sign in with your new password. If that doesn’t work, ' +
    'start again with a new code.',
} as const;

export interface ResetRefusal {
  /** At the field of the code. */
  codeError: string;
  /** At the field of the new password. */
  passwordError: string;
  /** Above the button. */
  line: FormLineContent | null;
}

export function resetRefusal(outcome: FormOutcome<unknown> | null): ResetRefusal {
  const nothing: ResetRefusal = { codeError: '', passwordError: '', line: null };
  const above = (text: string): ResetRefusal => ({ ...nothing, line: { text, problem: null } });

  if (!outcome) {
    return nothing;
  }

  if (outcome.kind === 'answerLost') {
    return outcome.repeatable
      ? above(sharedLine(outcome, RESET_WORDS.unreachable)!)
      : above(RESET_WORDS.mayHaveWorked);
  }

  if (outcome.kind === 'refused') {
    // An earlier try may have used up the code, so nothing is said about the code or about saving.
    if (outcome.afterNoAnswer) {
      return above(RESET_WORDS.mayHaveWorked);
    }

    if (outcome.code === 'wrong_reset_code') {
      return { ...nothing, codeError: RESET_WORDS.wrongCode };
    }

    // After many wrong codes the server says this, and only ever for a wrong one.
    if (outcome.code === 'too_many_attempts') {
      return { ...nothing, codeError: RESET_WORDS.wrongCodeAgain };
    }

    if (outcome.code === 'password_too_short') {
      return { ...nothing, passwordError: RESET_WORDS.tooShort };
    }

    if (outcome.code === 'password_too_long') {
      return { ...nothing, passwordError: RESET_WORDS.tooLong };
    }

    return {
      ...nothing,
      line: {
        text: RESET_WORDS.notSaved,
        problem: reportOf(RESET_WORDS.notSaved, outcome.error),
      },
    };
  }

  const text = sharedLine(outcome, RESET_WORDS.unreachable);

  return text ? above(text) : nothing;
}
