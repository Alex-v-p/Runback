import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { UnsavedChanges } from '../../shared/layers/unsaved';
import { FORM_LINES } from '../../shared/password-form/form-request';
import { apiInterceptors } from '../api/interceptors';
import { ERROR_TEXT } from '../format/errors';
import { Messages } from '../messages/messages';
import { SharedLook } from '../refresh/shared-look';
import { ServerReachability, ServerStatus } from '../server/server-status';
import { SignOut } from './sign-out';

describe('SignOut', () => {
  const reachability = signal<ServerReachability>('reachable');

  const nextTask = () => new Promise((resolve) => setTimeout(resolve));

  function setUp(): void {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideHttpClient(withInterceptors(apiInterceptors)),
        provideHttpClientTesting(),
        {
          provide: ServerStatus,
          useValue: { reachability, isAway: () => false, check: () => undefined },
        },
      ],
    });
  }

  const server = () => TestBed.inject(HttpTestingController);

  async function run() {
    TestBed.inject(SignOut).run();

    return sent();
  }

  /** Lets the question pass and Runback say that it is there. */
  async function sent() {
    await nextTask();
    server().expectOne('/api/health').flush({});

    return server().expectOne('/api/auth/sign-out');
  }

  const message = () => TestBed.inject(Messages).messages()[0];

  const noAnswer = () => new ProgressEvent('error');

  beforeEach(() => {
    reachability.set('reachable');
    setUp();
  });

  it('goes to Sign in once it worked', async () => {
    const request = await run();
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);

    request.flush(null);

    expect(navigate).toHaveBeenCalled();
  });

  it('asks for no new look at the library once it worked', async () => {
    const look = vi.spyOn(TestBed.inject(SharedLook), 'lookNow');

    vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);

    (await run()).flush(null);

    expect(look).not.toHaveBeenCalled();
  });

  it('says that the owner is still signed in when Runback refuses', async () => {
    (await run()).flush({}, { status: 500, statusText: 'x' });

    expect(message().text).toBe(ERROR_TEXT.signOutFailed);
    expect(message().actions.map((action) => action.label)).toEqual(['Try again', 'See details']);
  });

  it('offers Try again without an answer', async () => {
    (await run()).error(noAnswer(), { status: 0 });

    expect(message().text).toBe(ERROR_TEXT.signOutNoAnswer);
    expect(message().actions.map((action) => action.label)).toEqual(['Try again']);
  });

  it('shows at once that it is at work, until there is an answer', async () => {
    TestBed.inject(SignOut).run();
    await nextTask();

    expect(message().text).toBe('Signing out…');

    server().expectOne('/api/health').flush({});
    server().expectOne('/api/auth/sign-out').flush({}, { status: 500, statusText: 'x' });

    expect(
      TestBed.inject(Messages)
        .messages()
        .map((each) => each.text),
    ).toEqual([ERROR_TEXT.signOutFailed]);
  });

  it('sends nothing and says so when Runback is not there within 2 seconds', async () => {
    vi.useFakeTimers();

    TestBed.inject(SignOut).run();
    await vi.advanceTimersByTimeAsync(0);
    server().expectOne('/api/health');
    await vi.advanceTimersByTimeAsync(2_000);

    server().expectNone('/api/auth/sign-out');
    expect(
      TestBed.inject(Messages)
        .messages()
        .map((each) => each.text),
    ).toEqual([ERROR_TEXT.signOutAway]);

    vi.useRealTimers();
  });

  it('claims nothing about being signed in after a try that got no answer', async () => {
    (await run()).error(noAnswer(), { status: 0 });
    TestBed.inject(Messages).press(message().id, 'Try again');
    await nextTask();
    server().expectOne('/api/health').error(noAnswer(), { status: 0 });

    expect(message().text).toBe(FORM_LINES.awayAfterNoAnswer);
    expect(message().actions.map((action) => action.label)).toEqual(['Try again']);
  });

  it('counts a session that has ended already as signed out, and clears the messages', async () => {
    const request = await run();
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);

    TestBed.inject(Messages).failed('Your bookmark wasn’t saved.', { retry: () => undefined });
    request.flush({}, { status: 401, statusText: 'x' });

    expect(navigate).toHaveBeenCalled();
    expect(TestBed.inject(Messages).messages()).toEqual([]);
  });

  it('sends one request however often Sign out is chosen', async () => {
    TestBed.inject(SignOut).run();
    TestBed.inject(SignOut).run();
    await nextTask();
    await sent();
  });

  it('asks about unsaved text before the session ends', async () => {
    const unsaved = TestBed.inject(UnsavedChanges);

    unsaved.register(() => ({ line: 'Not saved.', discard: () => undefined }));
    TestBed.inject(SignOut).run();
    await nextTask();
    server().expectNone('/api/auth/sign-out');

    unsaved.question()!.answer(false);
    await nextTask();
    server().expectNone('/api/auth/sign-out');

    TestBed.inject(SignOut).run();
    unsaved.question()!.answer(true);
    await sent();
  });

  it('loses no typed text when signing out fails, and drops it once it worked', async () => {
    const discard = vi.fn();
    const unsaved = TestBed.inject(UnsavedChanges);
    let text: { line: string; discard: () => void } | null = { line: 'Not saved.', discard };

    unsaved.register(() => text);
    discard.mockImplementation(() => (text = null));

    TestBed.inject(SignOut).run();
    unsaved.question()!.answer(true);
    (await sent()).flush({}, { status: 500, statusText: 'x' });

    expect(discard).not.toHaveBeenCalled();

    vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    TestBed.inject(SignOut).run();
    unsaved.question()!.answer(true);
    (await sent()).flush(null);

    expect(discard).toHaveBeenCalled();
  });
});
