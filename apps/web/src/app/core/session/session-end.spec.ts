import { HttpClient, HttpContext, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { ApiClient } from '../api/api-client';
import { apiInterceptors } from '../api/interceptors';
import { RUNS_BY_ITSELF } from '../api/request-number';
import { SessionState } from './session-state';

describe('the end of a session', () => {
  let api: ApiClient;
  let server: HttpTestingController;
  let session: SessionState;
  let heard: boolean[];

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(withInterceptors(apiInterceptors)), provideHttpClientTesting()],
    });

    api = TestBed.inject(ApiClient);
    server = TestBed.inject(HttpTestingController);
    session = TestBed.inject(SessionState);
    heard = [];
  });

  afterEach(() => server.verify());

  /** A request that is refused; `heard` notes whether the session was marked when it says so. */
  function refused(): void {
    api.get('/thing').subscribe({ error: () => heard.push(session.signedOut()) });
    server.expectOne('/api/thing').flush({}, { status: 401, statusText: 'x' });
  }

  const status = () => server.expectOne('/api/auth/status');

  const because = (reason: string) => ({
    signed_out_because: reason,
    session_idle_days: 14,
    session_max_days: 60,
  });

  it('asks why before anything is marked or said, once for everything that is refused', () => {
    session.markSignedIn();
    refused();
    refused();

    expect(session.signedOut()).toBe(false);
    expect(heard).toEqual([]);

    status().flush(because('not_used'));

    expect(heard).toEqual([true, true]);
    expect(session.sessionEnd()?.signed_out_because).toBe('not_used');
  });

  it('marks it also when the reason cannot be asked', () => {
    session.markSignedIn();
    refused();
    status().error(new ProgressEvent('error'));

    expect(heard).toEqual([true]);
    expect(session.sessionEnd()).toBeNull();
  });

  it('asks nothing where there was no session on this visit', () => {
    refused();

    expect(heard).toEqual([true]);
  });

  it('drops a reason that comes after signing in again', () => {
    session.markSignedIn();
    refused();
    session.markSignedIn();
    status().flush(because('other_device'));

    expect(session.signedOut()).toBe(false);
  });

  it('does not end the new sign-in over a request that was sent under the old one', () => {
    session.markSignedIn();
    api.get('/slow').subscribe({ error: () => heard.push(session.signedOut()) });

    const slow = server.expectOne('/api/slow');

    session.markSignedIn();
    slow.flush({}, { status: 401, statusText: 'x' });

    expect(heard).toEqual([false]);
  });

  it('counts a refused change, and nothing that is only read or runs by itself', () => {
    const http = TestBed.inject(HttpClient);
    const refuse = (url: string) =>
      server.expectOne(url).flush({}, { status: 401, statusText: 'x' });
    const ignore = { error: () => undefined };
    const byItself = new HttpContext().set(RUNS_BY_ITSELF, true);

    session.markSignedOut();

    http.get('/api/thing').subscribe(ignore);
    refuse('/api/thing');
    http.put('/api/note', {}, { context: byItself }).subscribe(ignore);
    refuse('/api/note');
    http.post('/api/auth/sign-in', {}).subscribe(ignore);
    refuse('/api/auth/sign-in');

    expect(session.refusals()).toBe(0);

    http.post('/api/thing', {}).subscribe(ignore);
    refuse('/api/thing');

    expect(session.refusals()).toBe(1);
  });
});
