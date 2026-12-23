import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { apiInterceptors } from '../api/interceptors';
import { ServerStatus } from './server-status';

describe('ServerStatus', () => {
  it.each([
    { status: 502, body: '<html>Bad gateway</html>', expected: 'unreachable' },
    { status: 503, body: { code: 'database_unavailable' }, expected: 'failing' },
  ])('is $expected after a $status', ({ status, body, expected }) => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(withInterceptors(apiInterceptors)), provideHttpClientTesting()],
    });

    const serverStatus = TestBed.inject(ServerStatus);
    const server = TestBed.inject(HttpTestingController);

    server.expectOne('/api/health').flush(body, { status, statusText: 'Failed' });

    expect(serverStatus.reachability()).toBe(expected);
  });
});
