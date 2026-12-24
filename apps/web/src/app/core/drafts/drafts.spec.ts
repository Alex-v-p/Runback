import { TestBed } from '@angular/core/testing';

import { Drafts } from './drafts';

const DAY_MS = 24 * 60 * 60 * 1000;

describe('Drafts', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.useFakeTimers();
  });

  afterEach(() => vi.useRealTimers());

  const drafts = () => TestBed.inject(Drafts);

  it('gives typed text back until it is saved', () => {
    drafts().keep('note:1', 'Your note', { note: 'Try the bridge side' });

    expect(drafts().read('note:1')?.fields).toEqual({ note: 'Try the bridge side' });

    drafts().remove('note:1');

    expect(drafts().read('note:1')).toBeNull();
  });

  it('keeps it for 30 days and no longer', () => {
    drafts().keep('note:1', 'Your note', { note: 'Old' });
    vi.advanceTimersByTime(30 * DAY_MS);

    expect(drafts().read('note:1')).not.toBeNull();

    vi.advanceTimersByTime(1);

    expect(drafts().list()).toEqual([]);
    expect(localStorage.length).toBe(0);
  });

  it('never keeps a password or a code', () => {
    drafts().keep('form', 'Your changes', {
      name: 'Run A',
      newPassword: 'synthetic-value',
      resetCode: 'synthetic-value',
    });

    expect(drafts().read('form')?.fields).toEqual({ name: 'Run A' });
  });

  it('lists the one typed last first and removes all of them', () => {
    localStorage.setItem('runback.theme', 'light');
    drafts().keep('a', 'First', { text: 'a' });
    vi.advanceTimersByTime(1000);
    drafts().keep('b', 'Second', { text: 'b' });

    expect(
      drafts()
        .list()
        .map((draft) => draft.subject),
    ).toEqual(['Second', 'First']);

    drafts().removeAll();

    expect(drafts().list()).toEqual([]);
    expect(localStorage.getItem('runback.theme')).toBe('light');
  });
});
