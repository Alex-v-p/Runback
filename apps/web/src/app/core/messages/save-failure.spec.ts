import { ApiError } from '../api/api-error';
import { failureOf } from './save-failure';

describe('failureOf', () => {
  it.each([
    [401, 'not_signed_in', false],
    [403, 'csrf_failed', true],
    [429, 'too_many_attempts', true],
  ])(
    'never says "not saved" for a %s after a lost answer',
    (status, code, canTryAgain) => {
      const refusal = new ApiError(status, code, 'x', 'x');

      expect(failureOf(refusal, 'The name').kind).toBe('notSaved');
      expect(failureOf(refusal.asLaterTry(), 'The name')).toMatchObject({
        kind: 'unknown',
        canTryAgain,
      });
    },
  );
});
