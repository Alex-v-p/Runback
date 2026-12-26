import { DOCUMENT } from '@angular/common';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { AccessFrame } from './access-frame';

@Component({
  imports: [AccessFrame],
  template: `
    <app-access-frame heading="Sign in" [secureCookies]="secureCookies" [step]="step">
      <input type="password" />
    </app-access-frame>
  `,
})
class Page {
  secureCookies: boolean | null = true;

  step: number | null = null;
}

describe('AccessFrame', () => {
  async function open(
    secureCookies: boolean | null,
    isSecureContext: boolean,
    step: number | null = null,
  ) {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });

    const window = TestBed.inject(DOCUMENT).defaultView!;

    Object.defineProperty(window, 'isSecureContext', {
      configurable: true,
      value: isSecureContext,
    });

    const fixture = TestBed.createComponent(Page);

    fixture.componentInstance.secureCookies = secureCookies;
    fixture.componentInstance.step = step;
    await fixture.whenStable();

    return fixture.nativeElement as HTMLElement;
  }

  it('leaves nothing to type on an address that would not keep the sign-in', async () => {
    const page = await open(true, false);

    expect(page.querySelector('input')).toBeNull();
    expect(page.textContent).toContain('https://');
  });

  it('leaves nothing to type on http while it is not known whether that is allowed', async () => {
    const page = await open(null, false);

    expect(page.querySelector('input')).toBeNull();
  });

  it('shows the form on http where the server allows it', async () => {
    const page = await open(false, false);

    expect(page.querySelector('input')).not.toBeNull();
  });

  it('shows the form on a secure address, in the card and beside the setup steps', async () => {
    const card = await open(true, true);

    expect(card.querySelector('input')).not.toBeNull();

    TestBed.resetTestingModule();

    const steps = await open(true, true, 1);

    expect(steps.querySelector('input')).not.toBeNull();
  });
});
