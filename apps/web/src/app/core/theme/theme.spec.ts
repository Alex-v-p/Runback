import { TestBed } from '@angular/core/testing';

import { Theme } from './theme';

describe('Theme', () => {
  let deviceListener: ((event: { matches: boolean }) => void) | undefined;

  beforeEach(() => {
    localStorage.clear();

    vi.stubGlobal('matchMedia', () => ({
      matches: false,
      addEventListener: (_type: string, listener: (event: { matches: boolean }) => void) => {
        deviceListener = listener;
      },
      removeEventListener: () => undefined,
    }));
  });

  afterEach(() => vi.unstubAllGlobals());

  function shownOnDocument(): string | undefined {
    TestBed.tick();

    return document.documentElement.dataset['theme'];
  }

  it('is dark until something else is chosen', () => {
    TestBed.inject(Theme);

    expect(shownOnDocument()).toBe('dark');
  });

  it('shows light when light is chosen', () => {
    TestBed.inject(Theme).choose('light');

    expect(shownOnDocument()).toBe('light');
  });

  it('follows this device while that is chosen, also when the device changes', () => {
    TestBed.inject(Theme).choose('system');

    expect(shownOnDocument()).toBe('dark');

    deviceListener?.({ matches: true });

    expect(shownOnDocument()).toBe('light');
  });

  it('starts with the choice this device remembers', () => {
    localStorage.setItem('runback.theme', 'light');

    TestBed.inject(Theme);

    expect(shownOnDocument()).toBe('light');
  });
});
