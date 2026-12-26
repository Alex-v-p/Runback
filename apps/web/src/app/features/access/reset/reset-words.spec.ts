import { ApiError } from '../../../core/api/api-error';
import type { FormOutcome } from '../../../shared/password-form/form-request';
import { RESET_WORDS, resetRefusal } from './reset-words';

describe('resetRefusal', () => {
  const refused = (status: number, code: string, afterNoAnswer = false): FormOutcome<unknown> => ({
    kind: 'refused',
    code,
    error: new ApiError(status, code, 'x', 'x'),
    afterNoAnswer,
  });

  it.each([
    { outcome: refused(400, 'wrong_reset_code'), words: RESET_WORDS.wrongCode },
    { outcome: refused(429, 'too_many_attempts'), words: RESET_WORDS.wrongCodeAgain },
  ])('says at the field what a wrong code is', ({ outcome, words }) => {
    expect(resetRefusal(outcome)).toEqual({ codeError: words, passwordError: '', line: null });
  });

  it.each([
    refused(400, 'wrong_reset_code', true),
    { kind: 'answerLost', repeatable: false } as FormOutcome<unknown>,
  ])('claims nothing once an earlier try may have worked', (outcome) => {
    expect(resetRefusal(outcome).codeError).toBe('');
    expect(resetRefusal(outcome).line?.text).toBe(RESET_WORDS.mayHaveWorked);
  });

  it.each(['password_too_short', 'password_too_long'])('says %s at the password', (code) => {
    const refusal = resetRefusal(refused(400, code));

    expect(refusal.passwordError).not.toBe('');
    expect(refusal.line).toBeNull();
  });

  it('claims only that nothing was saved for a code it does not know', () => {
    expect(resetRefusal(refused(400, 'something_new')).line?.text).toBe(RESET_WORDS.notSaved);
  });

  it('offers See details when Runback could not save it', () => {
    expect(resetRefusal(refused(500, 'internal_error')).line?.problem).not.toBeNull();
  });
});
