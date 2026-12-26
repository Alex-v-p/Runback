import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { apiInterceptors } from '../../../core/api/interceptors';
import { Messages } from '../../../core/messages/messages';
import { SharedLook } from '../../../core/refresh/shared-look';
import { ServerStatus } from '../../../core/server/server-status';
import { SignOut } from '../../../core/session/sign-out';
import { Device, otherDevicesQuestion, usedWords } from './device-words';
import { DevicesSection } from './devices-section';

function device(id: string, label: string | null, current = false): Device {
  return {
    id,
    label,
    current,
    last_seen_at: '2026-12-09T10:00:00Z',
    signed_in_at: '2026-12-01T10:00:00Z',
    expires_at: '2027-03-01T10:00:00Z',
  };
}

const HERE = device('1', 'Firefox on Linux', true);

const PHONE = device('2', 'Chrome on Android');

const LAPTOP = device('3', 'Edge on Windows');

describe('DevicesSection', () => {
  let server: HttpTestingController;
  let fixture: ComponentFixture<DevicesSection>;
  let host: HTMLElement;

  const signOut = { run: vi.fn() };

  beforeEach(() => {
    signOut.run.mockReset();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideHttpClient(withInterceptors(apiInterceptors)),
        provideHttpClientTesting(),
        { provide: ServerStatus, useValue: { check: vi.fn(), isAway: () => false } },
        { provide: SignOut, useValue: signOut },
      ],
    });

    server = TestBed.inject(HttpTestingController);
  });

  async function open(items: Device[]) {
    fixture = TestBed.createComponent(DevicesSection);
    host = fixture.nativeElement;
    await fixture.whenStable();
    server.expectOne('/api/auth/sessions').flush({ items });
    server.expectOne('/api/auth/status').flush({ session_idle_days: 30, session_max_days: 90 });
    await fixture.whenStable();
  }

  const rows = () => [...host.querySelectorAll('li')];

  const names = () => rows().map((row) => row.querySelector('.font-semibold')!.textContent);

  const press = async (selector: string) => {
    host.querySelector<HTMLButtonElement>(selector)!.click();
    await fixture.whenStable();
  };

  const confirm = async () => {
    [...host.querySelectorAll<HTMLButtonElement>('dialog button')].at(-1)!.click();
    await fixture.whenStable();
  };

  const messages = () =>
    TestBed.inject(Messages)
      .messages()
      .map((message) => message.text);

  it('puts this device first and offers no sign-out of others when alone', async () => {
    await open([device('9', null), HERE]);

    expect(names()).toEqual(['Firefox on Linux', 'Unknown browser']);

    await open([HERE]);

    expect(host.querySelector('[data-others]')).toBeNull();
  });

  it('signs this device out at once', async () => {
    await open([HERE, LAPTOP]);
    await press('li:first-child button');

    expect(signOut.run).toHaveBeenCalled();
    expect(host.querySelector('app-dialog')).toBeNull();
  });

  it('asks before signing out one device, and takes its line away once it worked', async () => {
    await open([HERE, LAPTOP]);
    await press('li:last-child button');

    expect(host.textContent).toContain('Sign out Edge on Windows?');

    await confirm();
    server.expectOne({ method: 'DELETE', url: '/api/auth/sessions/3' }).flush(null);
    await fixture.whenStable();

    expect(names()).toEqual(['Firefox on Linux']);
    expect(messages()).toEqual(['Edge on Windows is signed out']);
  });

  it('keeps the line and says so when Runback couldn’t do it', async () => {
    await open([HERE, LAPTOP]);
    await press('li:last-child button');
    await confirm();
    server
      .expectOne('/api/auth/sessions/3')
      .flush({ code: 'internal_error' }, { status: 500, statusText: 'x' });
    await fixture.whenStable();

    expect(rows()).toHaveLength(2);
    expect(messages()).toEqual([
      'Edge on Windows is still signed in. Runback couldn’t sign it out.',
    ]);
  });

  it('names how many devices go, and how many went', async () => {
    await open([HERE, PHONE, LAPTOP]);
    await press('[data-others]');

    expect(host.textContent).toContain('Sign out 2 devices');

    await confirm();

    const late = { id: '4', label: 'Safari on iPad' };

    server.expectOne('/api/auth/sessions/sign-out-others').flush({ items: [PHONE, LAPTOP, late] });
    await fixture.whenStable();

    expect(names()).toEqual(['Firefox on Linux']);
    expect(messages()).toEqual(['3 devices signed out']);
  });

  it('takes away only the devices the server ended', async () => {
    const phoneAgain = device('5', 'Chrome on Android');

    await open([HERE, PHONE, LAPTOP]);
    await press('[data-others]');
    await confirm();
    TestBed.inject(SharedLook).lookNow();
    server.expectOne('/api/auth/sessions').flush({ items: [HERE, PHONE, LAPTOP, phoneAgain] });
    await fixture.whenStable();

    // The kept answer of a first run, after the phone had signed in again.
    server.expectOne('/api/auth/sessions/sign-out-others').flush({ items: [PHONE, LAPTOP] });
    await fixture.whenStable();
    server
      .match('/api/auth/sessions')
      .forEach((request) => request.flush({ items: [HERE, phoneAgain] }));
    await fixture.whenStable();

    expect(names()).toEqual(['Firefox on Linux', 'Chrome on Android']);
  });

  it('shows the first 10 and then all', async () => {
    const many = Array.from({ length: 14 }, (_, index) => device(`d${index}`, 'Edge on Windows'));

    await open(many);

    expect(rows()).toHaveLength(10);

    await press('ul + button');

    expect(rows()).toHaveLength(14);
  });
});

describe('the words of the devices', () => {
  const now = new Date('2026-12-26T12:00:00Z');

  it('says when a device was used', () => {
    expect(usedWords('2026-12-26T11:57:00Z', now)).toBe('Used just now');
    expect(usedWords('2026-12-26T09:15:00Z', now)).toBe('Used today at 10:15');
    expect(usedWords('2026-12-25T21:48:00Z', now)).toBe('Used yesterday at 22:48');
    expect(usedWords('2026-12-09T09:00:00Z', now)).toBe('Used 9 December');
    expect(usedWords('2025-12-09T09:00:00Z', now)).toBe('Used 9 December 2025');
  });

  it('counts calendar days when the clock goes back', () => {
    const late = new Date('2026-10-25T22:30:00Z');

    expect(usedWords('2026-10-24T10:00:00Z', late)).toBe('Used yesterday at 12:00');
  });

  it('names at most three devices in the question', () => {
    const others = ['A', 'B', 'C', 'D', 'E', 'F'].map((label) => device(label, label));

    expect(otherDevicesQuestion(others.slice(0, 3))).toMatch(/^A, B and C need/);
    expect(otherDevicesQuestion(others)).toMatch(/^A, B and 4 others need/);
  });
});
