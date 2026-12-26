import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { apiInterceptors } from '../../core/api/interceptors';
import { ServerStatus } from '../../core/server/server-status';
import { CarryOverDialog } from './carry-over-dialog';

describe('CarryOverDialog', () => {
  afterEach(() => (document.body.innerHTML = ''));

  it('can’t be cancelled while it saves', async () => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideHttpClient(withInterceptors(apiInterceptors)),
        provideHttpClientTesting(),
        { provide: ServerStatus, useValue: { isAway: signal(false), check: () => undefined } },
      ],
    });

    const fixture = TestBed.createComponent(CarryOverDialog);
    const element = fixture.nativeElement as HTMLElement;
    const closed = vi.fn();

    document.body.append(element);
    fixture.componentRef.setInput('entryId', 'r2');
    fixture.componentRef.setInput('fromContentId', 'c1');
    fixture.componentRef.setInput('facts', { kind: 'video', notes: 1 });
    fixture.componentInstance.closed.subscribe(closed);
    await fixture.whenStable();

    const button = (words: string) =>
      [...element.querySelectorAll('button')].find((each) =>
        each.textContent?.trim().startsWith(words),
      )!;

    button('Carry over').click();
    await fixture.whenStable();
    button('Cancel').click();

    expect(closed).not.toHaveBeenCalled();
  });
});
