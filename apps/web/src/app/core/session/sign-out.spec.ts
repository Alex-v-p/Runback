import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { apiInterceptors } from '../api/interceptors';
import { ERROR_TEXT } from '../format/errors';
import { Messages } from '../messages/messages';
import { ServerReachability, ServerStatus } from '../server/server-status';
import { SignOut } from './sign-out';

describe('SignOut', () => {
  const reachability = signal<ServerReachability>('reachable');

  function run() {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideHttpClient(withInterceptors(apiInterceptors)),
        provideHttpClientTesting(),
        { provide: ServerStatus, useValue: { reachability, check: () => undefined } },
      ],
    });

    TestBed.inject(SignOut).run();

    return TestBed.inject(HttpTestingController).expectOne('/api/auth/sign-out');
  }

  const message = () => TestBed.inject(Messages).messages()[0];

  beforeEach(() => reachability.set('reachable'));

  it('goes to Sign in once it worked', () => {
    const request = run();
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);

    request.flush(null);

    expect(navigate).toHaveBeenCalled();
  });

  it('says that the owner is still signed in when Runback refuses', () => {
    run().flush({}, { status: 500, statusText: 'x' });

    expect(message().text).toBe(ERROR_TEXT.signOutFailed);
    expect(message().actions.map((action) => action.label)).toEqual(['Try again', 'See details']);
  });

  it.each([
    { known: 'reachable' as const, expected: ERROR_TEXT.signOutNoAnswer },
    { known: 'unreachable' as const, expected: ERROR_TEXT.signOutAway },
  ])('offers Try again without an answer while Runback was $known', ({ known, expected }) => {
    reachability.set(known);

    run().error(new ProgressEvent('error'), { status: 0 });

    expect(message().text).toBe(expected);
    expect(message().actions.map((action) => action.label)).toEqual(['Try again']);
  });
});
