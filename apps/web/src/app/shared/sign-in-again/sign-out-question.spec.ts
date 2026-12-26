import { ApplicationRef } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { Drafts } from '../../core/drafts/drafts';
import { SessionState } from '../../core/session/session-state';
import { SharedDialogStack } from '../layers/shared-dialog';
import { SignOutQuestion, unsavedLine } from './sign-out-question';

describe('SignOutQuestion', () => {
  let question: SignOutQuestion;
  let drafts: Drafts;
  let stack: SharedDialogStack;

  beforeEach(() => {
    localStorage.clear();
    TestBed.configureTestingModule({ providers: [provideRouter([])] });

    question = TestBed.inject(SignOutQuestion);
    drafts = TestBed.inject(Drafts);
    stack = TestBed.inject(SharedDialogStack);
  });

  /** The answer arrives after the dialog has left the page. */
  async function answer(result: true | null) {
    stack.answer(stack.open()[0], result);
    await TestBed.inject(ApplicationRef).whenStable();
  }

  it('asks nothing without unsaved text', async () => {
    expect(await question.ask()).toBe(true);
    expect(stack.open()).toEqual([]);
  });

  it('asks at once, without fetching anything, about the text typed last', async () => {
    vi.useFakeTimers();
    drafts.keep('a', 'Your note in Session 9.mp4', { note: 'first' });
    vi.advanceTimersByTime(1_000);
    drafts.keep('b', 'Your note in Session 10.mp4', { note: 'second' });
    vi.useRealTimers();

    const stayed = question.ask();

    expect(stack.open().map((dialog) => dialog.request)).toEqual([
      'Your note in Session 10.mp4 is not saved.',
    ]);

    await answer(null);
    expect(await stayed).toBe(false);

    const left = question.ask();

    await answer(true);
    expect(await left).toBe(true);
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
