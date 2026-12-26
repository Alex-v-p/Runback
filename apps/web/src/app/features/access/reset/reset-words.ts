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
  unreachable: 'Runback can’t be reached. Nothing was saved. Try again in a moment.',
  // For when the first answer can't be had any more (design-m1-later.md).
  mayHaveWorked:
    'This may have worked already. Try to sign in with your new password. If that doesn’t work, ' +
    'start again with a new code.',
} as const;

export interface ResetRefusal {
  /** At the field of the code. */
  codeError: string;
  /** Above the button. */
  line: FormLineContent | null;
}

export function resetRefusal(outcome: FormOutcome<unknown> | null): ResetRefusal {
  const nothing: ResetRefusal = { codeError: '', line: null };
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
      const many = outcome.error.status === 429;

      return { ...nothing, codeError: many ? RESET_WORDS.wrongCodeAgain : RESET_WORDS.wrongCode };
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
