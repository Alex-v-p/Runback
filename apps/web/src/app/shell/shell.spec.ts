import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { apiInterceptors } from '../core/api/interceptors';
import { ServerStatus } from '../core/server/server-status';
import { Shell } from './shell';

describe('Shell demo label', () => {
  async function render(answer: (server: HttpTestingController) => void): Promise<HTMLElement> {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideHttpClient(withInterceptors(apiInterceptors)),
        provideHttpClientTesting(),
      ],
    });

    const fixture = TestBed.createComponent(Shell);

    answer(TestBed.inject(HttpTestingController));
    await fixture.whenStable();

    return fixture.nativeElement as HTMLElement;
  }

  const demoLabel = '[data-testid="demo-label"]';

  it.each([
    { mode: 'demo', shown: true },
    { mode: 'real', shown: false },
  ])('is shown in $mode mode: $shown', async ({ mode, shown }) => {
    const shell = await render((server) => server.expectOne('/api/app-info').flush({ mode }));

    expect(shell.querySelector(demoLabel) !== null).toBe(shown);
  });

  it('is hidden while the mode cannot be read', async () => {
    const shell = await render((server) =>
      server.expectOne('/api/app-info').flush({}, { status: 401, statusText: 'Unauthorized' }),
    );

    expect(shell.querySelector(demoLabel)).toBeNull();
  });

  it('appears after the next check when only the first app-info request failed', async () => {
    const shell = await render((server) => server.expectOne('/api/health').flush({ status: 'ok' }));
    const server = TestBed.inject(HttpTestingController);

    server.expectOne('/api/app-info').flush('', { status: 502, statusText: 'Bad Gateway' });
    TestBed.tick();
    server.expectNone('/api/app-info');

    TestBed.inject(ServerStatus).check();
    server.expectOne('/api/health').flush({ status: 'ok' });
    TestBed.tick();
    server.expectOne('/api/app-info').flush({ mode: 'demo' });
    TestBed.tick();

    expect(shell.querySelector(demoLabel)).not.toBeNull();
  });

  it('appears once the server is reachable after a failed start', async () => {
    const shell = await render((server) =>
      server.expectOne('/api/app-info').flush('', { status: 502, statusText: 'Bad Gateway' }),
    );
    const server = TestBed.inject(HttpTestingController);

    server.expectOne('/api/health').flush({ status: 'ok' });
    TestBed.tick();
    server.expectOne('/api/app-info').flush({ mode: 'demo' });
    TestBed.tick();

    expect(shell.querySelector(demoLabel)).not.toBeNull();
  });
});
