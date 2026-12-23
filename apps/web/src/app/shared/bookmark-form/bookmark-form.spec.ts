import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { apiInterceptors } from '../../core/api/interceptors';
import { Drafts } from '../../core/drafts/drafts';
import { ServerStatus } from '../../core/server/server-status';
import { BookmarkForm } from './bookmark-form';
import type { BookmarkSubject } from './subject';

const bookmark: BookmarkSubject = {
  id: 'b1',
  target: 'moment',
  positionMs: 4_356_000,
  title: 'Red warden',
  note: null,
  kind: 'video',
  fileName: 'Session 10.mp4',
  contentId: 'c1',
};

describe('BookmarkForm', () => {
  beforeEach(() => {
    localStorage.clear();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideHttpClient(withInterceptors(apiInterceptors)),
        provideHttpClientTesting(),
        {
          provide: ServerStatus,
          useValue: { isAway: signal(false), check: () => undefined },
        },
      ],
    });
  });

  afterEach(() => (document.body.innerHTML = ''));

  async function opened(subject: BookmarkSubject = bookmark) {
    const fixture = TestBed.createComponent(BookmarkForm);
    const element = fixture.nativeElement as HTMLElement;
    const closed = vi.fn();

    document.body.append(element);
    fixture.componentRef.setInput('subject', subject);
    fixture.componentInstance.closed.subscribe(closed);
    await fixture.whenStable();

    const button = (words: string) =>
      [...element.querySelectorAll('button')].find((each) =>
        each.textContent?.trim().startsWith(words),
      ) as HTMLButtonElement;
    const type = async (value: string) => {
      const name = element.querySelector('input')!;

      name.value = value;
      name.dispatchEvent(new Event('input'));
      await fixture.whenStable();
    };
    const press = async (words: string) => {
      button(words).click();
      await fixture.whenStable();
    };

    return { fixture, element, closed, button, type, press };
  }

  const requests = () => TestBed.inject(HttpTestingController);

  it('saves nothing until something differs, and then only once', async () => {
    const { element, button, type, press } = await opened();

    await press('Save');
    expect(button('Save').getAttribute('aria-disabled')).toBe('true');
    requests().expectNone('/api/library/bookmarks/b1');

    await type('Red warden, first try ');
    await press('Save');
    await press('Saving');
    element.querySelector('form')!.dispatchEvent(new Event('submit', { cancelable: true }));

    const [request, ...more] = requests().match('/api/library/bookmarks/b1');

    expect(more).toEqual([]);
    // As typed, with its space.
    expect(request.request.body).toEqual({ title: 'Red warden, first try ', note: null });
  });

  it('closes once it is saved and forgets the kept text', async () => {
    const { closed, type, press } = await opened();

    await type('New name');
    expect(TestBed.inject(Drafts).read('bookmark:b1')?.fields['title']).toBe('New name');

    await press('Save');
    requests()
      .expectOne('/api/library/bookmarks/b1')
      .flush({ bookmark: { id: 'b1' }, event_id: 'e1' });

    expect(closed).toHaveBeenCalled();
    expect(TestBed.inject(Drafts).read('bookmark:b1')).toBeNull();
  });

  it('makes a new bookmark of one that was removed on another device', async () => {
    const { fixture, element, type, press } = await opened();

    await type('New name');
    await press('Save');
    requests().expectOne('/api/library/bookmarks/b1').flush({}, { status: 404, statusText: 'x' });
    await fixture.whenStable();

    expect(element.textContent).toContain('This bookmark was removed on another device.');

    await press('Save as new');

    expect(requests().expectOne('/api/library/bookmarks').request.body).toMatchObject({
      content_id: 'c1',
      position_ms: 4_356_000,
      title: 'New name',
    });
  });

  it('asks before the cross drops what was typed', async () => {
    const { element, closed, type, press } = await opened();

    await type('New name');
    element.querySelector<HTMLButtonElement>('[aria-label="Close"]')!.click();
    await new Promise((resolve) => setTimeout(resolve));

    expect(element.textContent).toContain('The changes to this bookmark are not saved.');
    expect(closed).not.toHaveBeenCalled();

    await press('Leave');
    expect(closed).toHaveBeenCalled();
    expect(TestBed.inject(Drafts).read('bookmark:b1')).toBeNull();
  });
});
