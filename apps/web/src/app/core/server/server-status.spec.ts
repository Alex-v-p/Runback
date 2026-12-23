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

  it('replaces a check that is still pending', () => {
    const serverStatus = TestBed.inject(ServerStatus);
    const server = TestBed.inject(HttpTestingController);
    const first = server.expectOne('/api/health');

    serverStatus.check();

    expect(first.cancelled).toBe(true);
    server.expectOne('/api/health');
  });
});
