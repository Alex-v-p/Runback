/**
 * Signing out by hand in one tab sends the other tabs of this browser to Sign in too (A4). They load
 * anew, so nothing of the library stays in their memory or on their screen.
 */

import { addresses } from '../../core/addresses/addresses';
import { takeAskedPage } from '../../core/session/require-session';
import { leaveSignInNotice } from './sign-in-notice';

const SIGNED_OUT_KEY = 'runback.signedOutAt';

// The commands start with "/".
const SIGN_IN_PATH = `/${addresses.signIn().commands.slice(1).join('/')}`;

/** Pages that show nothing of the library. The later steps of First setup show folders. */
const PUBLIC_PATHS = /^\/(sign-in|reset|setup)\/?$/;

/** After signing out here has worked. */
export function tellOtherTabs(window: Window | null): void {
  window?.localStorage.setItem(SIGNED_OUT_KEY, String(Date.now()));
}

/** Listens for the other tabs. Returns how to stop. */
export function watchSignOutElsewhere(window: Window): () => void {
  let leaving = false;

  // Registered before the page asks "Leave site?" about unsaved names: after signing out, nothing
  // may keep the library on screen.
  const stayUnasked = (event: BeforeUnloadEvent) => {
    if (leaving) {
      event.stopImmediatePropagation();
    }
  };

  const signedOutElsewhere = (event: StorageEvent) => {
    if (event.key !== SIGNED_OUT_KEY || PUBLIC_PATHS.test(window.location.pathname)) {
      return;
    }

    // A later sign-in starts at Home, as after signing out in this tab.
    takeAskedPage(window.document);
    leaveSignInNotice(window, 'signedOut');
    leaving = true;
    window.location.replace(SIGN_IN_PATH);
  };

  window.addEventListener('beforeunload', stayUnasked);
  window.addEventListener('storage', signedOutElsewhere);

  return () => {
    window.removeEventListener('beforeunload', stayUnasked);
    window.removeEventListener('storage', signedOutElsewhere);
  };
}
