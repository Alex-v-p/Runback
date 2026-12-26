import { ERROR_TEXT, SignOutCause } from '../../core/format/errors';
import type { SessionEnd } from '../../core/session/session-state';

/** How a sign-in ended, in the words of Sign in (A4b) and of Sign in again (rule 141). */
export interface SignedOutWords {
  title: string;
  text: string;
  /** The first words of the dialog. */
  again: string;
}

export function signedOutWords(end: SessionEnd | null): SignedOutWords {
  const reason = end?.signed_out_because;
  let cause: SignOutCause = 'unknown';
  let days: number | undefined;
  let title = 'You were signed out';
  let text = 'Sign in to go on.';

  if (reason === 'not_used') {
    cause = 'thirty-days';
    days = end!.session_idle_days;
    title = `You were signed out after ${daysWords(days)}`;
    text = `A sign-in ends after ${daysWords(days)} without use. Sign in to go on.`;
  } else if (reason === 'too_old') {
    cause = 'ninety-days';
    days = end!.session_max_days;
    title = `You were signed out after ${daysWords(days)}`;
    text = `A sign-in lasts ${daysWords(days)} at most. Sign in to go on.`;
  } else if (
    reason === 'other_device' ||
    reason === 'password_changed' ||
    reason === 'password_reset'
  ) {
    // The server doesn't say what kind of device it was.
    cause = 'other-device';
    title = 'You were signed out on another device';
  }

  let again = ERROR_TEXT.signedOut(cause, days);

  if (days === 1) {
    again = again.replace('1 days', '1 day');
  }

  return { title, text, again };
}

function daysWords(days: number): string {
  return days === 1 ? '1 day' : `${days} days`;
}
