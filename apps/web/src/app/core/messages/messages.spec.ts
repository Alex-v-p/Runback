import { TestBed } from '@angular/core/testing';

import { ApiError, NO_ANSWER } from '../api/api-error';
import { Messages } from './messages';
import { ProblemReport } from './report';

describe('Messages', () => {
  let messages: Messages;

  const texts = () => messages.messages().map((message) => message.text);

  beforeEach(() => {
    vi.useFakeTimers();
    messages = TestBed.inject(Messages);
  });

  afterEach(() => vi.useRealTimers());

  it('keeps a message 8 seconds, one with a button 20 and a failed one until it is closed', () => {
    messages.worked('plain');
    vi.advanceTimersByTime(7_999);
    expect(texts()).toEqual(['plain']);

    vi.advanceTimersByTime(1);
    expect(texts()).toEqual([]);

    messages.worked('undoable', { undo: () => undefined });
    messages.failed('broken');
    vi.advanceTimersByTime(19_999);
    expect(texts()).toEqual(['broken', 'undoable']);

    vi.advanceTimersByTime(60_000);
    expect(texts()).toEqual(['broken']);
  });

  it('stands still under the mouse and the focus, and starts again after', () => {
    const id = messages.worked('plain');

    messages.hold(id, 'mouse');
    messages.hold(id, 'focus');
    messages.release(id, 'mouse');
    vi.advanceTimersByTime(60_000);
    expect(texts()).toEqual(['plain']);

    messages.release(id, 'focus');
    vi.advanceTimersByTime(8_000);
    expect(texts()).toEqual([]);
  });

  it('keeps every message when the owner asks for that', () => {
    messages.setKeepUntilClosed(true);
    messages.worked('plain');
    vi.advanceTimersByTime(60_000);

    expect(texts()).toEqual(['plain']);
  });

  it('keeps from the next message on, and lets all go when that is turned off', () => {
    messages.worked('earlier');
    messages.setKeepUntilClosed(true);
    vi.advanceTimersByTime(8_000);
    expect(texts()).toEqual([]);

    messages.worked('later');
    vi.advanceTimersByTime(60_000);
    expect(texts()).toEqual(['later']);

    messages.setKeepUntilClosed(false);
    vi.advanceTimersByTime(8_000);
    expect(texts()).toEqual([]);
  });

  it('shows one that worked and two that failed, the newest first', () => {
    messages.failed('first failure');
    messages.worked('first');
    messages.failed('second failure');
    messages.worked('second');
    messages.failed('third failure');

    expect(texts()).toEqual(['third failure', 'second', 'second failure']);
  });

  it('replaces the message about the same action, not another one with the same words', () => {
    messages.failed('sign-out failed', { subject: 'sign-out' });
    messages.failed('sign-out had no answer', { subject: 'sign-out' });
    expect(texts()).toEqual(['sign-out had no answer']);

    messages.failed('clip.mp4 wasn’t bookmarked.');
    messages.failed('clip.mp4 wasn’t bookmarked.');
    expect(texts()).toEqual(['clip.mp4 wasn’t bookmarked.', 'clip.mp4 wasn’t bookmarked.']);
  });

  it('keeps a failed message while its details are looked at', () => {
    const seeDetails = vi.fn();
    const id = messages.failed('broken', { seeDetails });

    messages.press(id, 'See details');

    expect(seeDetails).toHaveBeenCalled();
    expect(texts()).toEqual(['broken']);
  });

  it('undoes the newest message that has an Undo', () => {
    const undone: string[] = [];

    messages.worked('saved', { undo: () => undone.push('saved') });
    messages.failed('broken');

    expect(messages.undoNewest()).toBe(true);
    expect(messages.undoNewest()).toBe(false);
    expect(undone).toEqual(['saved']);
    expect(texts()).toEqual(['broken']);
  });

  it('ticks Funny in place and starts the time again', () => {
    const id = messages.worked('saved', {
      actions: [{ label: 'Funny', run: () => undefined, pressed: false }],
    });

    vi.advanceTimersByTime(15_000);
    messages.press(id, 'Funny');
    vi.advanceTimersByTime(15_000);

    expect(messages.messages()[0].actions[0].pressed).toBe(true);
  });

  it('offers Try again and See details after a refusal, with the reference', () => {
    const error = new ApiError(500, 'internal', 'x', 'x', 'aaaaaaaa-bbbb-cccc-dddd-00007f3a19c2');

    messages.saveFailed(error, { what: 'Your note', detail: 'detail', retry: () => undefined });

    const [message] = messages.messages();

    expect(message.actions.map((action) => action.label)).toEqual(['Try again', 'See details']);

    messages.press(message.id, 'See details');

    expect(TestBed.inject(ProblemReport).report()?.reference).toBe('7f3a-19c2');
  });

  it('offers Show it, not Try again, when it changed on another device', () => {
    const error = new ApiError(409, 'organisation_changed', 'x', 'x');
    const nothing = () => undefined;

    messages.saveFailed(error, { what: 'x', detail: 'x', retry: nothing, showIt: nothing });

    expect(messages.messages()[0].actions.map((action) => action.label)).toEqual(['Show it']);
  });

  it('offers Try again after no answer, and says that nothing is done twice', () => {
    const error = new ApiError(0, NO_ANSWER, 'x', 'x');

    messages.saveFailed(error, { what: 'Your note', detail: 'detail', retry: () => undefined });

    expect(texts()).toEqual(['Runback didn’t answer in time. Try again; nothing is done twice.']);
    expect(messages.messages()[0].actions.map((action) => action.label)).toEqual(['Try again']);
  });

  it.each([
    { code: 'request_saved', kind: 'worked' },
    { code: 'request_result_unknown', kind: 'failed' },
    { code: 'request_number_used', kind: 'failed' },
  ])('never says "wasn’t saved" or offers a repeat for $code', ({ code, kind }) => {
    const error = new ApiError(409, code, 'x', 'x');

    messages.saveFailed(error, { what: 'Your note', detail: 'detail', retry: () => undefined });

    expect(texts()[0]).not.toContain('wasn’t saved');
    expect(messages.messages()[0]).toMatchObject({ kind, actions: [] });
  });

  it('does not say "wasn’t saved" when the sign-in ended after a try without an answer', () => {
    const error = new ApiError(401, 'not_signed_in', 'x', 'x').asLaterTry();

    messages.saveFailed(error, { what: 'Your note', detail: 'detail', retry: () => undefined });

    expect(texts()[0]).toContain('can’t say whether');
  });

  it('takes changed_elsewhere as changed on another device', () => {
    const error = new ApiError(409, 'changed_elsewhere', 'x', 'x');

    messages.saveFailed(error, { what: 'x', detail: 'x', retry: () => undefined });

    expect(texts()[0]).toContain('changed on another device');
  });
});
