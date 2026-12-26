import { Location } from '@angular/common';
import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { apiInterceptors } from '../../../core/api/interceptors';
import { ServerStatus } from '../../../core/server/server-status';
import { SettingsList } from './settings-list';

describe('SettingsList', () => {
  let server: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideHttpClient(withInterceptors(apiInterceptors)),
        provideHttpClientTesting(),
        { provide: ServerStatus, useValue: { check: vi.fn(), isAway: () => false } },
      ],
    });

    server = TestBed.inject(HttpTestingController);
  });

  async function open(mode: 'demo' | 'real', backupOpen = false) {
    const fixture = TestBed.createComponent(SettingsList);

    fixture.componentRef.setInput('backupOpen', backupOpen);
    await fixture.whenStable();

    server
      .expectOne('/api/app-info')
      .flush({ mode, version: '1.0.0', time_zone: 'Europe/Brussels' });
    server.expectOne('/api/sources').flush({ items: [] });
    await fixture.whenStable();

    const host = fixture.nativeElement as HTMLElement;
    const backup = () => host.querySelector<HTMLButtonElement>('app-backup-line button');

    return { fixture, host, backup };
  }

  it('shows the version, the library and the time zone of the server', async () => {
    const { host } = await open('real');
    const values = [...host.querySelectorAll('dd')].map((each) => each.textContent?.trim());

    expect(values).toEqual(['1.0.0', 'Your own recordings', 'Brussels time']);
  });

  it('claims nothing about backups of own recordings', async () => {
    const { backup } = await open('real', true);

    expect(backup()).toBeNull();
  });

  it('changes the address when Backup is opened and closed by hand', async () => {
    const replaceState = vi.spyOn(TestBed.inject(Location), 'replaceState');
    const { fixture, backup } = await open('demo');

    backup()!.click();
    await fixture.whenStable();

    expect(backup()!.getAttribute('aria-expanded')).toBe('true');
    expect(replaceState).toHaveBeenLastCalledWith('/settings/backup', '', null);

    backup()!.click();

    expect(replaceState).toHaveBeenLastCalledWith('/settings', '', null);
  });

  it('keeps the rest working when the details can’t be loaded', async () => {
    const fixture = TestBed.createComponent(SettingsList);

    await fixture.whenStable();
    server.expectOne('/api/app-info').flush({}, { status: 500, statusText: 'x' });
    // All fine, so the words of the line depend on the library, which isn't known.
    const fine = {
      health: 'healthy',
      datasets: [],
      scan: null,
      last_complete_scan_at: '2026-12-22T10:00:00Z',
    };

    server.expectOne('/api/sources').flush({ items: [fine] });
    await fixture.whenStable();

    const host = fixture.nativeElement as HTMLElement;

    expect(host.textContent).toContain('These details couldn’t be loaded.');
    expect(host.textContent).toContain('State couldn’t be loaded');
    expect(host.textContent).toContain('See details');
    expect(host.querySelectorAll('li a')).toHaveLength(2);
  });
});
