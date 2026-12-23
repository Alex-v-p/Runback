import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { Button } from './button';
import { SAY_REASON } from './tap-reason';

@Component({
  imports: [Button],
  template: `
    <button
      appButton
      type="button"
      [blocked]="reason()"
      [busy]="busy()"
      (click)="presses = presses + 1"
    >
      Save
    </button>
  `,
})
class Host {
  readonly reason = signal('');
  readonly busy = signal('');
  presses = 0;
}

describe('Button', () => {
  let said: string[];

  beforeEach(() => {
    said = [];
    TestBed.configureTestingModule({
      providers: [{ provide: SAY_REASON, useValue: (reason: string) => said.push(reason) }],
    });
  });

  it('can be reached and does nothing but say why while it is greyed', async () => {
    const fixture = TestBed.createComponent(Host);
    const button = fixture.nativeElement.querySelector('button') as HTMLButtonElement;

    fixture.componentInstance.reason.set('Choose a game first');
    await fixture.whenStable();
    button.click();

    expect(button.disabled).toBe(false);
    expect(button.getAttribute('aria-disabled')).toBe('true');
    expect(fixture.componentInstance.presses).toBe(0);
    expect(said).toEqual(['Choose a game first']);

    fixture.componentInstance.reason.set('');
    await fixture.whenStable();
    button.click();

    expect(fixture.componentInstance.presses).toBe(1);
  });

  it('does not press twice while at work', async () => {
    const fixture = TestBed.createComponent(Host);
    const button = fixture.nativeElement.querySelector('button') as HTMLButtonElement;

    fixture.componentInstance.busy.set('Saving…');
    await fixture.whenStable();
    button.click();

    expect(fixture.componentInstance.presses).toBe(0);
  });

  it('says why after Enter or a finger, and not after a mouse, which has the hint', async () => {
    const fixture = TestBed.createComponent(Host);
    const button = fixture.nativeElement.querySelector('button') as HTMLButtonElement;

    const clickBy = (pointerType: string) =>
      button.dispatchEvent(
        new PointerEvent('click', { bubbles: true, cancelable: true, pointerType }),
      );

    fixture.componentInstance.reason.set('Still recording');
    await fixture.whenStable();
    clickBy('mouse');
    clickBy('');
    clickBy('touch');

    expect(said).toEqual(['Still recording', 'Still recording']);
  });
});
