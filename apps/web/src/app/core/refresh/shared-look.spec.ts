import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { ServerStatus } from '../server/server-status';
import { countNewItems } from './new-items';
import { SharedLook } from './shared-look';

describe('SharedLook', () => {
  const isAway = signal(false);
  const look = vi.fn();

  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-23T14:42:00Z'));
    isAway.set(false);
    look.mockClear();

    TestBed.configureTestingModule({
      providers: [{ provide: ServerStatus, useValue: { isAway } }],
    });
  });

  afterEach(() => vi.useRealTimers());

  function start(): () => void {
    const stop = TestBed.inject(SharedLook).register(look);

    TestBed.tick();

    return stop;
  }

  it('looks every 30 seconds until a part stops taking part', () => {
    const stop = start();

    vi.advanceTimersByTime(60_000);
    stop();
    vi.advanceTimersByTime(30_000);

    expect(look).toHaveBeenCalledTimes(2);
  });

  it('looks once when the window comes back to the front', () => {
    start();

    window.dispatchEvent(new Event('focus'));
    document.dispatchEvent(new Event('visibilitychange'));

    expect(look).toHaveBeenCalledTimes(1);
  });

  it('looks when Runback answers again', () => {
    start();

    isAway.set(true);
    TestBed.tick();
    expect(look).not.toHaveBeenCalled();

    isAway.set(false);
    TestBed.tick();

    expect(look).toHaveBeenCalledTimes(1);
  });

  it('counts what is new without moving the list', () => {
    expect(countNewItems(['a', 'b'], ['c', 'a', 'd'])).toBe(2);
  });
});
