import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { AnythingSearch } from './anything-search';

describe('AnythingSearch', () => {
  afterEach(() => vi.useRealTimers());

  async function searched(hits: object[]) {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });

    const fixture = TestBed.createComponent(AnythingSearch);
    const element = fixture.nativeElement as HTMLElement;
    const http = TestBed.inject(HttpTestingController);
    const field = element.querySelector('input')!;

    await fixture.whenStable();
    vi.useFakeTimers();
    field.value = 'Session';
    field.dispatchEvent(new Event('input'));
    vi.advanceTimersByTime(300);
    vi.useRealTimers();
    TestBed.tick();

    const request = http.expectOne((each) => each.url === '/api/library/quick-open');

    request.flush(hits);
    http.expectOne('/api/library/sources').flush([]);
    await fixture.whenStable();

    return { element, request: request.request };
  }

  it('asks for more than the recordings can fill', async () => {
    const { request } = await searched([]);

    expect(request.params.get('limit')).toBe('50');
  });

  it('does not say nothing has the name when it left a hit out', async () => {
    const { element } = await searched([
      { kind: 'recording', id: 'r1', title: 'Session 10', path: null, source_name: null },
    ]);

    expect(element.textContent).not.toContain('Nothing is called');
  });
});
