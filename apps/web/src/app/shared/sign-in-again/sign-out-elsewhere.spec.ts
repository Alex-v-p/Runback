import { takeSignInNotice } from './sign-in-notice';
import { watchSignOutElsewhere } from './sign-out-elsewhere';

describe('watchSignOutElsewhere', () => {
  const replace = vi.fn();

  function tabAt(pathname: string) {
    const listeners: ((event: StorageEvent) => void)[] = [];
    const tab = {
      location: { pathname, replace },
      document,
      sessionStorage,
      addEventListener: (_name: string, listener: (event: StorageEvent) => void) =>
        listeners.push(listener),
    };

    watchSignOutElsewhere(tab as unknown as Window);

    return (key: string) => listeners.forEach((listener) => listener({ key } as StorageEvent));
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
});
