import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { ServerStatus } from '../core/server/server-status';
import { ServerTrouble } from './server-trouble';

describe('ServerTrouble', () => {
  afterEach(() => vi.useRealTimers());

  it('counts down from the real delay, also between two ticks', async () => {
    vi.useFakeTimers();

    const nextTryAt = signal<Date | null>(null);

    TestBed.configureTestingModule({
      providers: [
        {
          provide: ServerStatus,
          useValue: {
            nextTryAt,
            isAway: () => false,
            successfulChecks: () => 0,
            lastReachedAt: () => null,
            check: () => undefined,
          },
        },
      ],
    });

    const fixture = TestBed.createComponent(ServerTrouble);

    // The try is planned 0.9 seconds after the last tick of the countdown.
    await vi.advanceTimersByTimeAsync(900);
    nextTryAt.set(new Date(Date.now() + 10_000));
    await vi.advanceTimersByTimeAsync(0);
    fixture.detectChanges();

    expect(fixture.nativeElement.textContent).toContain('in 10 seconds');
  });
});
