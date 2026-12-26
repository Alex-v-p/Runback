import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { apiInterceptors } from '../api/interceptors';
import { ServerStatus } from './server-status';

describe('ServerStatus', () => {
  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(withInterceptors(apiInterceptors)), provideHttpClientTesting()],
    });
  });

  afterEach(() => vi.useRealTimers());

  it.each([
    { status: 502, body: '<html>Bad gateway</html>', expected: 'unreachable' },
    { status: 503, body: { code: 'database_unavailable' }, expected: 'failing' },
  ])('is $expected after a $status', ({ status, body, expected }) => {
    const serverStatus = TestBed.inject(ServerStatus);
    const server = TestBed.inject(HttpTestingController);

    server.expectOne('/api/health').flush(body, { status, statusText: 'Failed' });

    expect(serverStatus.reachability()).toBe(expected);
  });

  it('notices a server that stops answering and gives up on the request', () => {
    vi.useFakeTimers();

    const serverStatus = TestBed.inject(ServerStatus);
    const server = TestBed.inject(HttpTestingController);

    server.expectOne('/api/health').flush({ status: 'ok' });
    expect(serverStatus.reachability()).toBe('reachable');

    vi.advanceTimersByTime(30_000);
    const hanging = server.expectOne('/api/health');

    vi.advanceTimersByTime(10_000);

    expect(serverStatus.reachability()).toBe('unreachable');
    expect(hanging.cancelled).toBe(true);
  });

  it('leaves a try that runs alone when another request fails', () => {
    const serverStatus = TestBed.inject(ServerStatus);
    const server = TestBed.inject(HttpTestingController);
    const first = server.expectOne('/api/health');

    serverStatus.check();

    expect(first.cancelled).toBe(false);
    server.expectNone('/api/health');
  });

  it('does not count another failed request as a try while Runback is away', () => {
    vi.useFakeTimers();

    const serverStatus = TestBed.inject(ServerStatus);
    const server = TestBed.inject(HttpTestingController);

    server.expectOne('/api/health').error(new ProgressEvent('error'));

    const next = serverStatus.nextTryAt();

    vi.advanceTimersByTime(1_000);
    serverStatus.check();

    server.expectNone('/api/health');
    expect(serverStatus.nextTryAt()).toBe(next);
  });

  it('replaces a try that is still pending on Try now', () => {
    const serverStatus = TestBed.inject(ServerStatus);
    const server = TestBed.inject(HttpTestingController);
    const first = server.expectOne('/api/health');

    serverStatus.tryNow();

    expect(first.cancelled).toBe(true);
    server.expectOne('/api/health');
  });

  it('tries again after 2, 5, 10 and then every 30 seconds, and at once on Try now', () => {
    vi.useFakeTimers();

    const serverStatus = TestBed.inject(ServerStatus);
    const server = TestBed.inject(HttpTestingController);
    const fail = () => server.expectOne('/api/health').error(new ProgressEvent('error'));

    fail();

    for (const delay of [2_000, 5_000, 10_000, 30_000, 30_000]) {
      vi.advanceTimersByTime(delay - 1);
      server.expectNone('/api/health');

      vi.advanceTimersByTime(1);
      fail();
    }

    serverStatus.tryNow();

    // No countdown while the try is running.
    expect(serverStatus.nextTryAt()).toBeNull();

    server.expectOne('/api/health').flush({ status: 'ok' });

    expect(serverStatus.isAway()).toBe(false);
    expect(serverStatus.nextTryAt()).toBeNull();
  });
});
