import { HttpClient, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { firstValueFrom } from 'rxjs';

import { SessionState } from '../session/session-state';
import { ApiClient } from './api-client';
import { ApiError } from './api-error';
import { apiInterceptors } from './interceptors';

describe('API interceptors', () => {
  let api: ApiClient;
  let server: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(withInterceptors(apiInterceptors)), provideHttpClientTesting()],
    });

    api = TestBed.inject(ApiClient);
    server = TestBed.inject(HttpTestingController);
    document.cookie = 'runback_csrf=test-token';
  });

  afterEach(() => {
    server.verify();
    document.cookie = 'runback_csrf=; max-age=0';
  });

  /** Answers one GET with a failure and returns what the caller receives. */
  async function failWith(status: number, body: string | object): Promise<ApiError> {
    const result = firstValueFrom(api.get('/thing')).catch((error: unknown) => error);

    server.expectOne('/api/thing').flush(body, { status, statusText: 'Failed' });

    return (await result) as ApiError;
  }

  it('maps a problem+json body to an ApiError', async () => {
    const error = await failWith(409, {
      title: 'Conflict',
      status: 409,
      code: 'already_exists',
      detail: 'That name is taken.',
      correlation_id: 'abc',
    });

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      status: 409,
      code: 'already_exists',
      detail: 'That name is taken.',
      correlationId: 'abc',
    });
  });

  it('reports a non-problem body as unexpected', async () => {
    const error = await failWith(502, '<html>Bad gateway</html>');

    expect(error).toMatchObject({ status: 502, code: 'unexpected' });
  });

  it('reports a request without an answer as unreachable', async () => {
    const result = firstValueFrom(api.get('/thing')).catch((error: unknown) => error);

    server.expectOne('/api/thing').error(new ProgressEvent('error'));

    expect(await result).toMatchObject({ status: 0, code: 'unreachable' });
  });

  it('signals signed out on 401 only', async () => {
    const session = TestBed.inject(SessionState);

    await failWith(403, {});
    expect(session.signedOut()).toBe(false);

    await failWith(401, {});
    expect(session.signedOut()).toBe(true);
  });

  it.each(['POST', 'PUT', 'PATCH', 'DELETE'])('sends the CSRF header on %s', (method) => {
    TestBed.inject(HttpClient).request(method, '/api/thing').subscribe();

    const { request } = server.expectOne('/api/thing');

    expect(request.headers.get('X-CSRF-Token')).toBe('test-token');
  });

  it.each(['GET', 'HEAD', 'OPTIONS'])('sends no CSRF header on %s', (method) => {
    TestBed.inject(HttpClient).request(method, '/api/thing').subscribe();

    const { request } = server.expectOne('/api/thing');

    expect(request.headers.has('X-CSRF-Token')).toBe(false);
  });

  it('never sends the CSRF token to another origin', () => {
    TestBed.inject(HttpClient).post('https://elsewhere.test/api/thing', null).subscribe();

    const { request } = server.expectOne('https://elsewhere.test/api/thing');

    expect(request.headers.has('X-CSRF-Token')).toBe(false);
  });
});
