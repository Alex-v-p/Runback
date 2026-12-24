import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { WritableSignal, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { apiInterceptors } from '../../core/api/interceptors';
import { Drafts } from '../../core/drafts/drafts';
import { WindowSize } from '../../core/navigation/window-size';
import { ServerStatus } from '../../core/server/server-status';
import { UnsavedChanges } from '../layers/unsaved';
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

  async function opened(subject: BookmarkSubject = bookmark, inline = false) {
    const fixture = TestBed.createComponent(BookmarkForm);
    const element = fixture.nativeElement as HTMLElement;
    const closed = vi.fn();

    document.body.append(element);
    fixture.componentRef.setInput('subject', subject);
    fixture.componentRef.setInput('inline', inline);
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
    expect(request.request.body).toEqual({ title: 'Red warden, first try ' });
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

  it.each([
    { target: 'file' as const, page: null },
    { target: 'page' as const, page: 2 },
  ])('makes a bookmark on a $target by its file alone', async ({ target, page }) => {
    const { press } = await opened({
      ...bookmark,
      id: null,
      target,
      page,
      positionMs: null,
      entryId: 'e1',
    });

    await press('Save');

    expect(requests().expectOne('/api/library/bookmarks').request.body).toMatchObject({
      content_id: null,
      entry_id: 'e1',
      position_ms: null,
      page_number: page,
    });
  });

  it('takes the stored text into a field that the kept text never changed', async () => {
    TestBed.inject(Drafts).keep('bookmark:b1', 'x', {
      title: 'Typed here',
      note: 'Old note',
      fromTitle: 'Red warden',
      fromNote: 'Old note',
    });

    const { element, press } = await opened({ ...bookmark, note: 'Note from the phone' });

    expect(element.querySelector('textarea')!.value).toBe('Note from the phone');
    expect(element.textContent).toContain('Kept on this device since');

    await press('Save');

    expect(requests().expectOne('/api/library/bookmarks/b1').request.body).toEqual({
      title: 'Typed here',
    });
  });

  it('offers no Try again where a new bookmark’s place is taken', async () => {
    const { fixture, element, button, type, press } = await opened({ ...bookmark, id: null });

    await type('Another name');
    await press('Save');
    requests()
      .expectOne('/api/library/bookmarks')
      .flush({ code: 'already_bookmarked' }, { status: 409, statusText: 'x' });
    await fixture.whenStable();

    expect(element.textContent).toContain('There is already a bookmark at 1:12:36.');
    expect(element.textContent).not.toContain('Try again');
    expect(button('Save').getAttribute('aria-disabled')).toBe('true');
  });

  it('says that saving as new failed too', async () => {
    const { fixture, element, type, press } = await opened();

    await type('New name');
    await press('Save');
    requests().expectOne('/api/library/bookmarks/b1').flush({}, { status: 404, statusText: 'x' });
    await fixture.whenStable();
    await press('Save as new');
    requests().expectOne('/api/library/bookmarks').flush({}, { status: 500, statusText: 'x' });
    await fixture.whenStable();

    expect(element.textContent).toContain('Your bookmark wasn’t saved.');
    expect(element.textContent).toContain('Try again');
  });

  it('removes once, however often the bin is pressed', async () => {
    const { element } = await opened();
    const bin = element.querySelector<HTMLButtonElement>('[aria-label="Remove bookmark"]')!;

    bin.click();
    bin.click();

    expect(requests().match('/api/library/bookmarks/b1')).toHaveLength(1);
  });

  it('does not remove while it saves', async () => {
    const { element, type, press } = await opened();

    await type('New name');
    await press('Save');
    element.querySelector<HTMLButtonElement>('[aria-label="Remove bookmark"]')!.click();

    const [request, ...more] = requests().match('/api/library/bookmarks/b1');

    expect(request.request.method).toBe('PATCH');
    expect(more).toEqual([]);
  });

  it('has the cursor in the name beside the video and gives the focus back', async () => {
    const opener = document.body.appendChild(document.createElement('button'));

    opener.focus();

    const { fixture, element } = await opened(bookmark, true);

    await Promise.resolve();
    expect(document.activeElement).toBe(element.querySelector('input'));

    fixture.destroy();
    await Promise.resolve();
    expect(document.activeElement).toBe(opener);
  });

  it('gives the focus to the button that came back in its place', async () => {
    const { fixture } = await opened(bookmark, true);
    const pencil = document.createElement('button');

    fixture.componentRef.setInput('focusAfter', () => pencil);
    await fixture.whenStable();
    fixture.destroy();
    document.body.append(pencil);
    await Promise.resolve();

    expect(document.activeElement).toBe(pencil);
  });

  it('does not follow its link while it saves', async () => {
    const { fixture, element, closed, type, press } = await opened();

    fixture.componentRef.setInput('link', { commands: ['/'], queryParams: {} });
    await type('New name');
    await press('Save');
    element.querySelector<HTMLAnchorElement>('form a')!.click();
    await fixture.whenStable();

    expect(TestBed.inject(UnsavedChanges).question()).toBeNull();
    expect(closed).not.toHaveBeenCalled();
  });

  it.each([true, false])(
    'keeps no old text when the answer comes after Leave (form gone: %s)',
    async (isGone) => {
      const { fixture, type, press } = await opened();

      await type('New name');
      await press('Save');

      const unsaved = TestBed.inject(UnsavedChanges);
      const mayLeave = unsaved.mayLeave();

      unsaved.question()!.answer(true);
      await mayLeave;

      if (isGone) {
        fixture.destroy();
      }

      requests()
        .expectOne('/api/library/bookmarks/b1')
        .flush({ bookmark: { id: 'b1' }, event_id: 'e1' });

      expect(TestBed.inject(Drafts).list()).toEqual([]);
    },
  );

  it('leaves the text alone that was typed in the form opened again', async () => {
    const { fixture, type, press } = await opened();

    await type('New name');
    await press('Save');
    fixture.destroy();

    const again = await opened();

    await again.type('Newer name');
    requests()
      .expectOne('/api/library/bookmarks/b1')
      .flush({ bookmark: { id: 'b1' }, event_id: 'e1' });

    expect(TestBed.inject(Drafts).read('bookmark:b1')?.fields['title']).toBe('Newer name');
  });

  it('keeps what was typed while a new bookmark was made under its id', async () => {
    const { type, press } = await opened({ ...bookmark, id: null });

    await type('First name');
    await press('Save');
    await type('Second name');
    requests()
      .expectOne('/api/library/bookmarks')
      .flush({ bookmark: { id: 'b7' }, event_id: 'e1' });

    expect(TestBed.inject(Drafts).list()).toHaveLength(1);
    expect(TestBed.inject(Drafts).read('bookmark:b7')?.fields['title']).toBe('Second name');
  });

  describe('typed on after a lost answer', () => {
    const post = () => requests().expectOne({ method: 'POST', url: '/api/library/bookmarks' });
    const patch = (id: string) => requests().expectOne(`/api/library/bookmarks/${id}`);
    const look = () =>
      requests().expectOne((each) => each.method === 'GET' && each.url.endsWith('/bookmarks'));
    const lost = new ProgressEvent('error');
    const made = {
      id: 'b7',
      content_id: 'c1',
      position_ms: 4_356_000,
      page_number: null,
      title: 'Red wardn',
      note: null,
    };

    /** A new bookmark whose answer is lost, corrected and saved again: its repeat. */
    async function corrected() {
      const form = await opened({ ...bookmark, id: null });

      await form.type('Red wardn');
      await form.press('Save');
      post().error(lost);
      await form.type('Red warden');
      await form.press('Save');

      const repeat = post();

      expect(repeat.request.body).toMatchObject({ title: 'Red wardn' });

      return { ...form, repeat };
    }

    const refuse = (request: ReturnType<typeof post>, code: string, status = 409) =>
      request.flush({ code }, { status, statusText: 'x' });

    it('changes the bookmark that the first try made', async () => {
      const { element, closed, repeat } = await corrected();

      repeat.flush({ bookmark: made, event_id: 'e1' });

      const change = patch('b7');

      expect(change.request.method).toBe('PATCH');
      expect(change.request.body).toEqual({ title: 'Red warden' });
      change.flush({ bookmark: { id: 'b7' }, event_id: 'e2' });

      expect(element.textContent).not.toContain('There is already a bookmark');
      expect(closed).toHaveBeenCalledTimes(1);
      expect(TestBed.inject(Drafts).list()).toEqual([]);
    });

    it('makes it with the new text when the first try had saved nothing', async () => {
      const { repeat } = await corrected();

      refuse(repeat, 'internal', 500);

      expect(post().request.body).toMatchObject({ title: 'Red warden' });
    });

    it('keeps everything while the first try still runs', async () => {
      const { fixture, element, closed, repeat } = await corrected();

      refuse(repeat, 'request_still_running', 503);
      await fixture.whenStable();

      requests().expectNone('/api/library/bookmarks');
      expect(element.textContent).toContain('didn’t answer in time');
      expect(element.querySelector('input')!.value).toBe('Red warden');
      expect(closed).not.toHaveBeenCalled();
    });

    it.each(['request_saved', 'request_result_unknown'])(
      'looks which one it is after %s, and changes that',
      async (code) => {
        const { repeat } = await corrected();

        refuse(repeat, code);
        look().flush({ items: [made], next_cursor: null, total: 1 });

        expect(patch('b7').request.body).toEqual({ title: 'Red warden' });
      },
    );

    it('makes it when nobody could say and it is not there', async () => {
      const { repeat } = await corrected();

      refuse(repeat, 'request_result_unknown');
      look().flush({ items: [], next_cursor: null, total: 0 });

      expect(post().request.body).toMatchObject({ title: 'Red warden' });
    });

    it('does not write over the bookmark of another device', async () => {
      const { fixture, element, repeat } = await corrected();

      refuse(repeat, 'request_result_unknown');
      look().flush({ items: [{ ...made, title: 'Theirs' }], next_cursor: null, total: 1 });
      refuse(post(), 'already_bookmarked');
      await fixture.whenStable();

      expect(element.textContent).toContain('There is already a bookmark');
    });

    it('sends nothing when it cannot look', async () => {
      const { fixture, element, repeat } = await corrected();

      refuse(repeat, 'request_result_unknown');
      look().error(lost);
      await fixture.whenStable();

      requests().expectNone('/api/library/bookmarks');
      expect(element.textContent).toContain('can’t say whether this was saved');
    });

    it('can put back the old name, which the lost try may have changed', async () => {
      const { type, press } = await opened();

      await type('Blue warden');
      await press('Save');
      patch('b1').error(lost);
      await type('Red warden');
      await press('Save');
      refuse(patch('b1'), 'request_result_unknown');

      expect(patch('b1').request.body).toEqual({ title: 'Red warden' });
    });
  });

  it('leaves the text of the form opened again when only the answer was lost', async () => {
    const { fixture, type, press } = await opened();

    await type('New name');
    await press('Save');
    fixture.destroy();

    const again = await opened();

    await again.type('Newer name');
    requests()
      .expectOne('/api/library/bookmarks/b1')
      .flush({ code: 'request_saved' }, { status: 409, statusText: 'x' });

    expect(TestBed.inject(Drafts).read('bookmark:b1')?.fields['title']).toBe('Newer name');
  });

  it('saves with Ctrl Enter in the note', async () => {
    const { element, type } = await opened();

    await type('New name');
    element
      .querySelector('textarea')!
      .dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true, bubbles: true }));

    requests().expectOne('/api/library/bookmarks/b1');
  });

  it('asks only about its own text when the form beside the video is cancelled', async () => {
    TestBed.inject(UnsavedChanges).register(() => ({
      line: 'The name of a card is not saved.',
      discard: () => expect.unreachable(),
    }));

    const { closed, press } = await opened(bookmark, true);

    await press('Cancel');

    expect(closed).toHaveBeenCalled();
    expect(TestBed.inject(UnsavedChanges).question()).toBeNull();
  });

  it('lets the browser close without a warning, as the text is kept here', async () => {
    const { type } = await opened();

    await type('New name');

    const leaving = new Event('beforeunload', { cancelable: true });

    window.dispatchEvent(leaving);

    expect(leaving.defaultPrevented).toBe(false);
  });

  it('keeps the picture above the part of the sheet that scrolls', async () => {
    const { element } = await opened({ ...bookmark, stillSrc: '/still.jpg' });

    expect(element.querySelector('[pinned] img')).not.toBeNull();
    expect(element.querySelector('form img')).toBeNull();
  });

  it('keeps the second in view on a low phone, where the picture is hidden', async () => {
    vi.stubGlobal('innerHeight', 320);
    vi.spyOn(TestBed.inject(WindowSize), 'phone').mockReturnValue(true);

    const { element } = await opened({ ...bookmark, stillSrc: '/still.jpg' });
    const isScrolledOrHidden = (each: Element) => each.closest('[data-body], [hidden]') !== null;

    expect(isScrolledOrHidden(element.querySelector('[pinned] img')!)).toBe(true);

    const title = element.querySelector('dialog h2')!;

    expect(title.textContent).toContain('1:12:36');
    expect(isScrolledOrHidden(title)).toBe(false);

    vi.unstubAllGlobals();
  });

  it('says that the typed text stays while Runback can’t be reached', async () => {
    const { fixture, element } = await opened();

    (TestBed.inject(ServerStatus).isAway as WritableSignal<boolean>).set(true);
    await fixture.whenStable();

    expect(element.textContent).toContain('Runback can’t be reached. What you typed stays here.');
  });
});
