import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { addresses } from '../../core/addresses/addresses';
import { WindowSize } from '../../core/navigation/window-size';
import { DetailsPanel } from './details-panel';
import type { DetailsSubject } from './subject';

const subject: DetailsSubject = {
  id: 'r13',
  name: 'Session 13.mp4',
  kind: 'video',
  states: [],
  stillSrc: '',
  contentId: 'c13',
  lengthMs: 9_000_000,
  sizeBytes: 100,
  folder: { source: 'Recordings', path: '2025/minecraft', link: addresses.folder('recordings') },
  menu: [],
};

describe('DetailsPanel', () => {
  afterEach(() => (document.body.innerHTML = ''));

  async function opened() {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: WindowSize, useValue: { phone: signal(false), wide: signal(true) } },
      ],
    });

    const opener = document.body.appendChild(document.createElement('button'));

    opener.focus();

    const fixture = TestBed.createComponent(DetailsPanel);
    const element = fixture.nativeElement as HTMLElement;
    const closed = vi.fn();

    document.body.append(element);
    fixture.componentRef.setInput('subject', subject);
    fixture.componentInstance.closed.subscribe(closed);
    await fixture.whenStable();

    return { fixture, element, opener, closed };
  }

  it('has the focus when it opens and gives it back', async () => {
    const { fixture, element, opener, closed } = await opened();

    expect(document.activeElement?.getAttribute('aria-label')).toBe('Close the details');

    element.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }));
    expect(closed).toHaveBeenCalled();

    fixture.destroy();
    await Promise.resolve();
    expect(document.activeElement).toBe(opener);
  });

  it('offers nine places of the recording once their pictures are there', async () => {
    const { fixture, element } = await opened();

    TestBed.inject(HttpTestingController)
      .expectOne('/api/media/c13/seek-sheets')
      .flush({
        interval_ms: 90_000,
        sheets: [{ index: 0, state: 'ready', columns: 10, frames: Array(100).fill(0) }],
      });
    await fixture.whenStable();

    const places = [...element.querySelectorAll('[aria-label^="Go to"]')];

    expect(places.length).toBe(9);
    expect(places[1].getAttribute('href')).toBe('/watch/r13?t=1000000');
  });
});
