import { ComponentFixture, TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';

import { AccountSettings } from '../../../core/account/account-settings';
import { Shortcuts } from '../../../core/keyboard/shortcuts';
import { ServerStatus } from '../../../core/server/server-status';
import { ColoursSection } from './colours-section';
import { KeyboardSection, SAVED_SHOWN_MS } from './keyboard-section';

describe('the settings of Account', () => {
  const values = signal({ theme: 'dark', single_keys: true, keep_messages: false });

  const account = { values, change: vi.fn() };

  let away = false;

  beforeEach(() => {
    away = false;
    account.change.mockReset();
    account.change.mockResolvedValue(true);
    TestBed.configureTestingModule({
      providers: [
        { provide: AccountSettings, useValue: account },
        { provide: ServerStatus, useValue: { isAway: () => away } },
      ],
    });
  });

  afterEach(() => vi.useRealTimers());

  async function open<Part>(part: new () => Part) {
    const fixture = TestBed.createComponent(part) as ComponentFixture<Part>;

    await fixture.whenStable();

    return { fixture, host: fixture.nativeElement as HTMLElement };
  }

  it('saves a colour at once', async () => {
    const { host } = await open(ColoursSection);

    host.querySelector<HTMLInputElement>('input[value="light"]')!.click();

    expect(account.change).toHaveBeenCalledWith({ theme: 'light' });
  });

  it('says Saved for 3 seconds after a switch was saved', async () => {
    const { fixture, host } = await open(KeyboardSection);

    vi.useFakeTimers();
    host.querySelector<HTMLButtonElement>('[role="switch"]')!.click();
    await vi.advanceTimersByTimeAsync(0);
    fixture.detectChanges();

    expect(account.change).toHaveBeenCalledWith({ single_keys: false });
    expect(host.textContent).toContain('Saved');

    await vi.advanceTimersByTimeAsync(SAVED_SHOWN_MS);
    fixture.detectChanges();

    expect(host.textContent).not.toContain('Saved');
  });

  it('says nothing of a switch that wasn’t saved', async () => {
    account.change.mockResolvedValue(false);

    const { fixture, host } = await open(KeyboardSection);

    host.querySelector<HTMLButtonElement>('[role="switch"]')!.click();
    await fixture.whenStable();

    expect(host.textContent).not.toContain('Saved');
  });

  it('says nothing of an earlier press once a later one failed', async () => {
    let first: (saved: boolean) => void = () => undefined;

    account.change.mockReturnValueOnce(new Promise<boolean>((resolve) => (first = resolve)));
    account.change.mockResolvedValueOnce(false);

    const { fixture, host } = await open(KeyboardSection);
    const press = () => host.querySelector<HTMLButtonElement>('[role="switch"]')!.click();

    press();
    press();
    first(true);
    await fixture.whenStable();

    expect(host.textContent).not.toContain('Saved');
  });

  it('greys the switches while Runback can’t be reached, but not Show all keys', async () => {
    away = true;

    const { host } = await open(KeyboardSection);
    const showList = vi.spyOn(TestBed.inject(Shortcuts), 'showList');

    host.querySelector<HTMLButtonElement>('[role="switch"]')!.click();
    host.querySelector<HTMLButtonElement>('button[appbutton]')!.click();

    expect(account.change).not.toHaveBeenCalled();
    expect(showList).toHaveBeenCalled();
  });
});
