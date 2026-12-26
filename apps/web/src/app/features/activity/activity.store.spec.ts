import { Location } from '@angular/common';
import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { ActivatedRoute, Router, convertToParamMap, provideRouter } from '@angular/router';
import { BehaviorSubject } from 'rxjs';

import { apiErrorInterceptor } from '../../core/api/interceptors';
import { ActivityStore } from './activity.store';
import { historyLine } from '../../shared/activity-line/activity-line.testing';

describe('ActivityStore', () => {
  const params = new BehaviorSubject<Record<string, string>>({});

  function create(query: Record<string, string> = {}, { entryId = '', state = {} } = {}) {
    const path = convertToParamMap(entryId ? { entryId } : {});

    params.next(query);

    TestBed.configureTestingModule({
      providers: [
        ActivityStore,
        provideHttpClient(withInterceptors([apiErrorInterceptor])),
        provideHttpClientTesting(),
        provideRouter([]),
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

    // What the history holds for this entry, also after Back and a reload.
    TestBed.inject(Location).replaceState('/activity', '', state);

    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const store = TestBed.inject(ActivityStore);

    TestBed.tick();

    return { store, navigate, http: TestBed.inject(HttpTestingController) };
  }

  const listRequest = (http: HttpTestingController) =>
    http.expectOne((request) => request.url === '/api/activity');

  beforeEach(() => {
    vi.useFakeTimers({ now: new Date('2026-12-23T12:00:00Z') });
  });

  afterEach(() => vi.useRealTimers());

  it('asks for 60 lines and puts them under their days in Brussels', () => {
    const { store, http } = create();
    const request = listRequest(http);

    expect(request.request.params.get('limit')).toBe('60');
    request.flush({
      items: [
        // Just after midnight in Brussels.
        historyLine({ id: 'a', occurred_at: '2026-12-22T23:30:00Z' }),
        historyLine({ id: 'b', occurred_at: '2026-12-22T20:00:00Z' }),
      ],
      next_cursor: null,
    });

    expect(store.days().map((day) => [day.heading, day.lines.length])).toEqual([
      ['Today, Wednesday 23 December', 1],
      ['Yesterday, Tuesday 22 December', 1],
    ]);
  });

  it('asks for what the address says, and leaves out what it does not know', () => {
    const { http } = create({
      q: 'warden',
      when: '7d',
      who: 'you',
      kind: 'games,nonsense',
      result: 'failed,cancelled',
      about: 'game:12',
    });
    const asked = listRequest(http).request.params;

    expect(asked.get('q')).toBe('warden');
    expect(asked.get('from_date')).toBe('2026-12-17');
    expect(asked.has('to_date')).toBe(false);
    expect(asked.get('actor')).toBe('owner');
    expect(asked.getAll('kind')).toEqual(['games']);
    expect(asked.getAll('result')).toEqual(['failed', 'cancelled']);
    expect(asked.get('about')).toBe('game:12');
  });

  it('does not search for one letter', () => {
    const { store, http } = create({ q: 'w' });

    expect(listRequest(http).request.params.has('q')).toBe(false);
    expect(store.narrowed()).toBe(false);
  });

  it('drops a slow answer for filters that are no longer chosen', () => {
    const { store, http } = create();
    const older = listRequest(http);

    params.next({ who: 'runback' });
    TestBed.tick();

    const newer = listRequest(http);

    expect(older.cancelled).toBe(true);
    newer.flush({ items: [historyLine({ id: 'new' })], next_cursor: null, total: 1 });
    expect(store.list.items().map((line) => line.id)).toEqual(['new']);
    expect(store.total()).toBe(1);
  });

  it('starts at the day of an entry that a link opened, not one opened from the list', () => {
    const opened = { entryId: 'old', state: { fromList: true } };
    const fromList = create({}, opened);

    expect(listRequest(fromList.http).request.params.has('around')).toBe(false);
    expect(fromList.store.startsInThePast()).toBe(false);

    TestBed.resetTestingModule();

    const fromLink = create({}, { entryId: 'old' });

    expect(listRequest(fromLink.http).request.params.get('around')).toBe('old');
  });

  it('shows all entries when the link names something unknown', () => {
    const { store, http, navigate } = create({ about: 'thing:1' });

    listRequest(http).flush(
      { code: 'unknown_about', status: 422 },
      { status: 422, statusText: 'Refused' },
    );
    TestBed.tick();

    expect(store.unknownLink()).toBe(true);
    expect(navigate).toHaveBeenCalledWith(['/', 'activity'], { queryParams: {}, replaceUrl: true });
  });
});
