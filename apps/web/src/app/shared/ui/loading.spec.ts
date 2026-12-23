import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import type { LoadPhase } from '../../core/api/load';
import { Loading } from './loading';

describe('Loading', () => {
  it('shows nothing, shapes, the slow line and the failure as the load goes on', async () => {
    const phase = signal<LoadPhase>('waiting');
    const reload = vi.fn();
    const fixture = TestBed.createComponent(Loading);
    const element = fixture.nativeElement as HTMLElement;

    fixture.componentRef.setInput('load', { phase, reload });
    fixture.componentRef.setInput('part', 'Games');

    const shown = async (next: LoadPhase) => {
      phase.set(next);
      await fixture.whenStable();

      return {
        shapes: element.querySelector('app-shapes') !== null,
        tryAgain: element.querySelector('button') !== null,
      };
    };

    expect(await shown('waiting')).toEqual({ shapes: false, tryAgain: false });
    expect(await shown('shapes')).toEqual({ shapes: true, tryAgain: false });
    expect(await shown('slow')).toEqual({ shapes: true, tryAgain: true });
    expect(await shown('failed')).toEqual({ shapes: false, tryAgain: true });

    element.querySelector('button')?.click();

    expect(reload).toHaveBeenCalled();
  });

  it('keeps the focus in place when Try again takes itself away, and says a failed page', async () => {
    const phase = signal<LoadPhase>('failed');
    const reload = () => phase.set('shapes');
    const fixture = TestBed.createComponent(Loading);
    const element = fixture.nativeElement as HTMLElement;

    document.body.append(element);
    fixture.componentRef.setInput('load', { phase, reload });

    for (const part of ['', 'Games']) {
      fixture.componentRef.setInput('part', part);
      phase.set('failed');
      await fixture.whenStable();

      const said = element.querySelector('[role="alert"]')?.textContent;
      const button = element.querySelector('button') as HTMLButtonElement;

      expect(said).toBe(part ? '' : 'This page couldn’t be loaded');

      button.focus();
      button.click();
      await fixture.whenStable();

      expect(element.contains(document.activeElement)).toBe(true);
    }

    element.remove();
  });

  it('keeps the focus in place when a look by itself brings the content', async () => {
    const phase = signal<LoadPhase>('failed');
    const fixture = TestBed.createComponent(Loading);
    const element = fixture.nativeElement as HTMLElement;

    document.body.append(element);
    fixture.componentRef.setInput('load', { phase, reload: vi.fn() });
    await fixture.whenStable();
    element.querySelector('button')?.focus();

    phase.set('ready');
    await fixture.whenStable();

    expect(document.activeElement).toBe(element);

    element.remove();
  });
});
