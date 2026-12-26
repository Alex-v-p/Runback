import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { PageOpening } from './page-opening';

describe('Try again on a page that could not be fetched', () => {
  /** Fails to open `address` while the browser shows `shown`, and presses Try again. */
  async function tryAgain(address: string, shown: string) {
    const { pathname, search, hash } = new URL(shown, 'http://localhost');
    const location = { pathname, search, hash, assign: vi.fn(), reload: vi.fn() };
    const history = { state: null, replaceState: vi.fn() };
    const view = { location, history, performance, scrollY: 0, scrollTo: vi.fn() };

    TestBed.configureTestingModule({
      providers: [
        provideRouter([{ path: '**', loadComponent: () => Promise.reject(new Error('gone')) }]),
      ],
    });

    const opening = TestBed.inject(PageOpening);

    // The window of the test can't be told not to load.
    Object.assign(opening, { view });

    await TestBed.inject(Router)
      .navigateByUrl(address)
      .catch(() => undefined);

    expect(opening.phase()).toBe('failed');
    opening.reload();

    return { location, history };
  }

  it.each(['/games/g/playthroughs/p#note', '/settings/sources/files#missing', '/games?year=2024'])(
    'loads %s anew when that is what is open',
    async (address) => {
      const { location } = await tryAgain(address, address);

      expect(location.reload).toHaveBeenCalledTimes(1);
      expect(location.assign).not.toHaveBeenCalled();
    },
  );

  it('loads it also when only the fragment is another', async () => {
    const { location, history } = await tryAgain('/files#missing', '/files');

    expect(history.replaceState).toHaveBeenCalledWith(null, '', '/files#missing');
    expect(location.reload).toHaveBeenCalledTimes(1);
  });

  it('goes to another page by its address', async () => {
    const { location } = await tryAgain('/games/g#note', '/games');

    expect(location.assign).toHaveBeenCalledWith('/games/g#note');
    expect(location.reload).not.toHaveBeenCalled();
  });
});
