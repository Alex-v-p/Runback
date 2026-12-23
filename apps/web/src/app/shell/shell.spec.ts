import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { apiInterceptors } from '../core/api/interceptors';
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
});
