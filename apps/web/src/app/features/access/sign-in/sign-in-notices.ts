import type { components } from '../../../core/api/generated/schema';
import type { NoticeTone } from '../../../shared/sign-in-again/notice-box';
import type { SignInNotice } from '../../../shared/sign-in-again/sign-in-notice';
import { signedOutWords } from '../../../shared/sign-in-again/signed-out-cause';

type AuthStatus = components['schemas']['AuthStatus'];

export interface Notice {
  tone: NoticeTone;
  title: string;
  text: string;
}

const LEFT: Readonly<Record<SignInNotice, Notice>> = {
  signedOut: {
    tone: 'ok',
    title: 'You’re signed out',
    text: 'Runback shows nothing on this device until you sign in again.',
  },
  passwordChanged: {
    tone: 'ok',
    title: 'Your password is changed',
    text: 'Every device is signed out, this one too. Sign in with your new password.',
  },
  firstTryWorked: {
    tone: 'info',
    title: 'Your first try worked after all',
    text: 'Sign in with the new password you typed then.',
  },
  alreadySetUp: {
    tone: 'info',
    title: 'Runback is already set up',
    text:
      'Sign in with the password you chose. Wasn’t that you? Choose “Forgot your password?” to ' +
      'make a new one with a code from your server.',
  },
  setUpElsewhere: {
    tone: 'info',
    title: 'Runback was just set up on another device',
    text:
      'Nothing you typed here was saved. Sign in with the password chosen there. Wasn’t that ' +
      'you? Choose “Forgot your password?” to make a new one with a code from your server.',
  },
};

const SETUP_UNFINISHED: Notice = {
  tone: 'info',
  title: 'Setup isn’t finished',
  text: 'Your password is saved. After signing in you choose your folders.',
};

/**
 * The one box above the form, or none. `sentASignIn`: this browser still sends a sign-in, which the
 * server may no longer know at all, so it can't give a cause.
 */
export function signInNotice(
  left: SignInNotice | null,
  status: AuthStatus,
  sentASignIn: boolean,
): Notice | null {
  if (left) {
    return LEFT[left];
  }

  if (!status.setup_finished) {
    return SETUP_UNFINISHED;
  }

  if (status.signed_out_because === 'sign_out') {
    return LEFT.signedOut;
  }

  if (!status.signed_out_because && !sentASignIn) {
    return null;
  }

  const words = signedOutWords(status);

  return { tone: 'info', title: words.title, text: words.text };
}
