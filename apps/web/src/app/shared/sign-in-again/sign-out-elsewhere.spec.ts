import { takeSignInNotice } from './sign-in-notice';
import { watchSignOutElsewhere } from './sign-out-elsewhere';

describe('watchSignOutElsewhere', () => {
  const replace = vi.fn();

  function tabAt(pathname: string) {
    const listeners: Record<string, (event: unknown) => void> = {};
    const tab = {
      location: { pathname, replace },
      document,
      sessionStorage,
      addEventListener: (name: string, listener: (event: unknown) => void) =>
        (listeners[name] = listener),
    };

    watchSignOutElsewhere(tab as unknown as Window);

    const stored = (key: string) => listeners['storage']({ key });

    /** True when other listeners of the page are kept from asking "Leave site?". */
    const unloadUnasked = () => {
      const stop = vi.fn();

      listeners['beforeunload']({ stopImmediatePropagation: stop });

      return stop.mock.calls.length > 0;
    };

    return Object.assign(stored, { unloadUnasked });
  }

  beforeEach(() => {
    sessionStorage.clear();
    replace.mockReset();
  });

  it('sends a tab with the library to Sign in, which says so once', () => {
    tabAt('/games')('runback.signedOutAt');

    expect(replace).toHaveBeenCalledWith('/sign-in');
    expect(takeSignInNotice(window)).toBe('signedOut');
    expect(takeSignInNotice(window)).toBeNull();
  });

  it('leaves a public page, and other changes of the storage, alone', () => {
    tabAt('/reset')('runback.signedOutAt');
    tabAt('/games')('runback.draft.x');

    expect(replace).not.toHaveBeenCalled();
  });

  it('also leaves the folders of First setup, without being held back', () => {
    const tab = tabAt('/setup/folders');

    expect(tab.unloadUnasked()).toBe(false);

    tab('runback.signedOutAt');

    expect(replace).toHaveBeenCalled();
    expect(tab.unloadUnasked()).toBe(true);
  });
});
