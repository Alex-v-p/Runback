import { ERROR_TEXT } from '../../core/format/errors';
import { formatCount } from '../../core/format/numbers';

const MOST_CHARACTERS = 200;

/** Why a name can't be given to a playthrough (P-1 to P-3), or null when it can. */
export function playthroughNameError(
  name: string,
  taken: string[],
  gameTitle: string,
): string | null {
  const wanted = name.trim();
  const length = Array.from(wanted).length;

  if (length === 0) {
    return 'Give it a name.';
  }

  if (length > MOST_CHARACTERS) {
    return ERROR_TEXT.nameTooLong(formatCount(length));
  }

  const same = taken.find((other) => other.toLocaleLowerCase() === wanted.toLocaleLowerCase());

  return same === undefined ? null : `${gameTitle} already has a playthrough called ${same}.`;
}
