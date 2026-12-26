import { TestBed } from '@angular/core/testing';

import { Drafts } from '../../core/drafts/drafts';
import { SessionState } from '../../core/session/session-state';
import { SignOutDialogs, SignOutQuestion, unsavedLine } from './sign-out-question';

describe('SignOutQuestion', () => {
  const open = vi.fn();

  let question: SignOutQuestion;
  let drafts: Drafts;

  beforeEach(() => {
    localStorage.clear();
    open.mockReset();
    TestBed.configureTestingModule({
      providers: [{ provide: SignOutDialogs, useValue: { open } }],
    });

    question = TestBed.inject(SignOutQuestion);
    drafts = TestBed.inject(Drafts);
  });

  it('asks nothing without unsaved text', async () => {
    expect(await question.ask()).toBe(true);
    expect(open).not.toHaveBeenCalled();
  });

  it('names the text typed last, and only Sign out goes on', async () => {
    vi.useFakeTimers();
    drafts.keep('a', 'Your note in Session 9.mp4', { note: 'first' });
    vi.advanceTimersByTime(1_000);
    drafts.keep('b', 'Your note in Session 10.mp4', { note: 'second' });
    vi.useRealTimers();

    open.mockResolvedValueOnce(null).mockResolvedValueOnce(true);

    expect(await question.ask()).toBe(false);
    expect(await question.ask()).toBe(true);
    expect(open).toHaveBeenCalledWith('Your note in Session 10.mp4 is not saved.');
  });

  it('removes the text only once signing out has worked, not when a sign-in ends', () => {
    const session = TestBed.inject(SessionState);

    drafts.keep('a', 'Your note in Session 9.mp4', { note: 'kept' });
    session.markSignedOut();
    TestBed.tick();

    expect(drafts.list()).toHaveLength(1);

    session.end();
    TestBed.tick();

    expect(drafts.list()).toEqual([]);
    expect(localStorage.getItem('runback.signedOutAt')).not.toBeNull();
  });

  it('speaks of changes in the plural', () => {
    expect(unsavedLine('The changes to a bookmark in A.mp4')).toContain(' are not saved.');
  });
});
