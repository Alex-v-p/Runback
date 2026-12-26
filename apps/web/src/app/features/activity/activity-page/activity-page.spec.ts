import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActivatedRoute, Params, Router, convertToParamMap, provideRouter } from '@angular/router';
import { BehaviorSubject } from 'rxjs';

import { apiErrorInterceptor } from '../../../core/api/interceptors';
import { WindowSize } from '../../../core/navigation/window-size';
import { SharedLook } from '../../../core/refresh/shared-look';
import { historyLine } from '../../../shared/activity-line/activity-line.testing';
import { ENTRY_PANEL_IS_BUILT } from '../entry/entry-panel';
import { ActivityPage } from './activity-page';

describe('ActivityPage', () => {
  let fixture: ComponentFixture<ActivityPage>;
  let element: HTMLElement;
  let http: HttpTestingController;

  async function shown(
    query: Params = {},
    { entryId = '', isPhone = false, entryIsBuilt = true } = {},
  ) {
    const params = new BehaviorSubject<Params>(query);
    const path = convertToParamMap(entryId ? { entryId } : {});

    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(withInterceptors([apiErrorInterceptor])),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: ENTRY_PANEL_IS_BUILT, useValue: entryIsBuilt },
        { provide: WindowSize, useValue: { phone: signal(isPhone), wide: signal(!isPhone) } },
        {
          provide: ActivatedRoute,
          useValue: {
            queryParams: params,
            paramMap: new BehaviorSubject(path),
            snapshot: { queryParams: query, paramMap: path },
          },
        },
      ],
    });

    vi.spyOn(TestBed.inject(Router), 'navigate').mockImplementation((_, extras) => {
      params.next(extras?.queryParams ?? {});

      return Promise.resolve(true);
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(ActivityPage);
    element = fixture.nativeElement;
    document.body.append(element);
    await settle();
  }

  async function settle(): Promise<void> {
    TestBed.tick();
    await fixture.whenStable();
  }

  const listRequest = () => http.expectOne((request) => request.url === '/api/activity');

  async function answer(body: object): Promise<void> {
    listRequest().flush({ next_cursor: null, ...body });
    await settle();
  }

  async function fail(status: number, code = 'problem'): Promise<void> {
    listRequest().flush({ code, status }, { status, statusText: 'Refused' });
    await settle();
  }

  const buttons = () => [...element.querySelectorAll('button')];

  const button = (words: string) =>
    buttons().find(
      (each) => each.textContent?.trim() === words || each.getAttribute('aria-label') === words,
    );

  async function press(words: string): Promise<void> {
    const found = button(words)!;

    found.focus();
    found.click();
    await settle();
  }

  const titles = () =>
    [...element.querySelectorAll('app-activity-line a[data-roving]')].map((each) =>
      each.textContent?.trim(),
    );

  const line = (id: string, occurred_at = '2026-12-20T10:00:00Z') =>
    historyLine({ id, title: id, occurred_at });

  const hasFocus = () => element.contains(document.activeElement);

  afterEach(() => (document.body.innerHTML = ''));

  it('does not ask to open a line before an entry can open', async () => {
    await shown({}, { entryIsBuilt: false });
    await answer({ items: [line('a')] });

    expect(element.textContent).not.toContain('Open a line');
  });

  it('tells nothing yet apart from nothing that fits', async () => {
    await shown();
    await answer({ items: [] });

    expect(element.textContent).toContain('Nothing has happened yet');
    expect(element.querySelector('input')).toBeNull();
    expect(button('Clear all filters')).toBeUndefined();
  });

  it.each([
    [{ q: 'roof' }, true, false],
    [{ who: 'you' }, false, true],
    [{ q: 'roof', who: 'you' }, true, true],
  ])('offers to clear what narrows the list to nothing: %o', async (query, words, filters) => {
    await shown(query);
    await answer({ items: [], total: 0 });

    expect(element.textContent).toContain('No entry fits');
    expect(!!element.querySelector('app-state-panel button')).toBe(true);
    expect(!!button('Clear all filters')).toBe(filters);
    expect(
      !!element.querySelector('app-state-panel')?.textContent?.includes('Clear the words'),
    ).toBe(words);
  });

  it('names words of signs alone, and gives the title the focus once they are cleared', async () => {
    await shown({ q: '--' });
    await answer({ items: [], total: 0 });

    expect(element.textContent).toContain('No line has “--”. Try another word.');

    // Not by its words: the cross in the search field has the same ones.
    element.querySelector<HTMLButtonElement>('app-state-panel button')!.click();
    await settle();

    expect(document.activeElement?.hasAttribute('data-page-title')).toBe(true);
  });

  it('tries a failed page again and keeps the focus on the page', async () => {
    await shown();
    await fail(500);

    expect(element.textContent).toContain('Activity couldn’t be loaded');
    expect(element.querySelector('[role="alert"]')?.textContent).toBeTruthy();

    await press('Try again');
    expect(hasFocus()).toBe(true);

    await answer({ items: [line('a')] });
    expect(titles()).toEqual(['a']);
  });

  it('keeps the focus on the page after Clear all', async () => {
    await shown({ who: 'you' });
    await answer({ items: [line('a')], total: 1 });

    await press('Clear all');

    expect(hasFocus()).toBe(true);
  });

  it('keeps the focus on the page after a chip of the phone leaves', async () => {
    await shown({ who: 'runback' }, { isPhone: true });
    await answer({ items: [line('a')], total: 1 });

    await press('Remove filter: Runback');

    expect(hasFocus()).toBe(true);
  });

  it('holds new lines back until Show them', async () => {
    await shown();
    await answer({ items: [line('a')] });

    TestBed.inject(SharedLook).lookNow();
    await settle();
    const newer = Array.from({ length: 100 }, (_, index) => line(`new ${index}`));
    await answer({ items: [...newer, line('a')] });

    expect(titles()).toEqual(['a']);
    expect(element.textContent).toContain('Many new entries.');

    await press('Show them');
    expect(titles()).toHaveLength(101);
  });

  it('starts at the day of a linked entry and adds the newer lines above', async () => {
    await shown({}, { entryId: 'old' });
    const request = listRequest();

    expect(request.request.params.get('around')).toBe('old');
    request.flush({ items: [line('old')], next_cursor: null, newer_cursor: 'up', total: 37 });
    await settle();

    // Not all 37 are below the start.
    expect(element.textContent).toContain('That’s all.');

    await press('Newer entries');
    const newer = listRequest().request;

    expect(newer.params.get('cursor')).toBe('up');
    expect(newer.params.get('sort')).toBe('oldest');
  });

  it('puts the newer lines above and drops the button at the newest', async () => {
    await shown({}, { entryId: 'old' });
    await answer({ items: [line('old')], newer_cursor: 'up' });

    await press('Newer entries');
    await answer({
      items: [line('newer', '2026-12-21T10:00:00Z'), line('newest', '2026-12-22T10:00:00Z')],
    });

    expect(titles()).toEqual(['newest', 'newer', 'old']);
    expect(button('Newer entries')).toBeUndefined();
    expect(hasFocus()).toBe(true);
  });

  it('leaves the day of the entry once the filters change', async () => {
    await shown({}, { entryId: 'old' });
    await answer({ items: [line('old')], newer_cursor: 'up' });

    await press('You');

    expect(listRequest().request.params.has('around')).toBe(false);
  });

  it('loads the ordinary list for a link to an entry that is not there', async () => {
    await shown({}, { entryId: 'gone' });
    await fail(404, 'not_found');

    expect(listRequest().request.params.has('around')).toBe(false);
  });
});
