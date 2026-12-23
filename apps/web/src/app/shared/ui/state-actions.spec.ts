import { TestBed } from '@angular/core/testing';

import { StateActions } from './state-actions';

describe('StateActions', () => {
  it('greys what sends something and not what only opens a page', async () => {
    const fixture = TestBed.createComponent(StateActions);

    fixture.componentRef.setInput('state', 'cantBeReached');
    fixture.componentRef.setInput('blocked', 'Runback can’t be reached');
    await fixture.whenStable();

    const buttons = [...fixture.nativeElement.querySelectorAll('button')] as HTMLElement[];

    expect(buttons.map((button) => button.getAttribute('aria-disabled'))).toEqual([null, 'true']);
  });
});
