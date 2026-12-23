import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { MovingPreview } from './moving-preview';

describe('MovingPreview', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
  });

  afterEach(() => vi.useRealTimers());

  function render() {
    const fixture = TestBed.createComponent(MovingPreview);

    fixture.componentRef.setInput('contentId', 'c1');
    fixture.componentRef.setInput('lengthMs', 60_000);
    fixture.detectChanges();

    const point = (type: string) => {
      const event = new Event(type) as Event & { pointerType: string; clientX: number };

      event.pointerType = 'mouse';
      event.clientX = 0;
      (fixture.nativeElement as HTMLElement).dispatchEvent(event);
    };

    return { point, server: TestBed.inject(HttpTestingController) };
  }

  it('asks for the pictures only after the mouse rested half a second', () => {
    const { point, server } = render();

    point('pointerenter');
    vi.advanceTimersByTime(400);
    point('pointerleave');
    vi.advanceTimersByTime(500);
    server.expectNone('/api/media/c1/seek-sheets');

    point('pointerenter');
    vi.advanceTimersByTime(500);
    server.expectOne('/api/media/c1/seek-sheets');
  });
});
