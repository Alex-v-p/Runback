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
});
