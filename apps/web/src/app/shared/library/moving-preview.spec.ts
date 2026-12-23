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

    return { fixture, point, server: TestBed.inject(HttpTestingController) };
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

  const sheets = (state: string) => ({
    interval_ms: 1_000,
    sheets: [{ index: 0, state, columns: 10, frames: [] }],
  });

  it('forgets the pictures when it gets another recording', () => {
    const { fixture, point, server } = render();

    point('pointerenter');
    vi.advanceTimersByTime(500);

    const old = server.expectOne('/api/media/c1/seek-sheets');

    fixture.componentRef.setInput('contentId', 'c2');
    fixture.detectChanges();

    expect(old.cancelled).toBe(true);

    point('pointerenter');
    vi.advanceTimersByTime(500);
    server.expectOne('/api/media/c2/seek-sheets');
  });

  it('asks again on a next rest while the pictures are being made', () => {
    const { point, server } = render();

    point('pointerenter');
    vi.advanceTimersByTime(500);
    server.expectOne('/api/media/c1/seek-sheets').flush(sheets('running'));
    point('pointerleave');
    point('pointerenter');
    vi.advanceTimersByTime(500);
    server.expectOne('/api/media/c1/seek-sheets').flush(sheets('ready'));
    point('pointerleave');
    point('pointerenter');
    vi.advanceTimersByTime(500);
    server.expectNone('/api/media/c1/seek-sheets');
  });

  it('leaves a row free to scroll until the finger has held', () => {
    const { fixture } = render();
    const host = fixture.nativeElement as HTMLElement;

    fixture.componentRef.setInput('holdFirst', true);
    fixture.detectChanges();

    const touch = (type: string, clientX: number) => {
      const event = new Event(type, { cancelable: true }) as Event & { touches: object[] };

      event.touches = [{ clientX, clientY: 0 }];
      host.dispatchEvent(event);

      return event.defaultPrevented;
    };

    expect(host.classList).not.toContain('touch-pan-y');

    touch('touchstart', 0);
    expect(touch('touchmove', 30)).toBe(false);

    touch('touchstart', 0);
    vi.advanceTimersByTime(300);
    expect(touch('touchmove', 2)).toBe(true);
  });
});
