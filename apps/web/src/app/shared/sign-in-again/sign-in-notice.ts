/**
 * What Sign in says above the form, when the page that leads there knows it (A6). Kept in the tab
 * until Sign in has read it once, so it also survives the reload that another tab's sign-out makes,
 * and is gone after the next one.
 */

const NOTICE_KEY = 'runback.signInNotice';

const NOTICES = [
  'signedOut',
  'passwordChanged',
  'firstTryWorked',
  'alreadySetUp',
  'setUpElsewhere',
] as const;

export type SignInNotice = (typeof NOTICES)[number];

/** Call before going to Sign in. */
export function leaveSignInNotice(window: Window | null, notice: SignInNotice): void {
  window?.sessionStorage.setItem(NOTICE_KEY, notice);
}

export function takeSignInNotice(window: Window | null): SignInNotice | null {
  const left = window?.sessionStorage.getItem(NOTICE_KEY);

  window?.sessionStorage.removeItem(NOTICE_KEY);

  return NOTICES.find((notice) => notice === left) ?? null;
}
