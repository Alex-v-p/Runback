import { provideHttpClient, withInterceptors } from '@angular/common/http';
import {
  HttpTestingController,
  TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { apiInterceptors } from '../api/interceptors';
import { Shortcuts } from '../keyboard/shortcuts';
import { Messages } from '../messages/messages';
import { SharedLook } from '../refresh/shared-look';
import { ServerStatus } from '../server/server-status';
import { SessionState } from '../session/session-state';
import { AccountSettings, Preferences } from './account-settings';

const STORED: Preferences = {
  theme: 'dark',
  single_keys: true,
  keep_messages: false,
  viewer_details: true,
  viewer_outline: false,
  pdf_page_list: true,
  pdf_fit: 'width',
};

describe('AccountSettings', () => {
  let server: HttpTestingController;
  let settings: AccountSettings;

  beforeEach(() => {
    localStorage.clear();

    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(withInterceptors(apiInterceptors)),
        provideHttpClientTesting(),
        {
          provide: ServerStatus,
          useValue: { isAway: signal(false), check: () => undefined },
        },
      ],
    });

    server = TestBed.inject(HttpTestingController);
    settings = TestBed.inject(AccountSettings);
    loads().flush(STORED);
  });

  const request = (method: string) =>
    server.expectOne(
      (each) => each.method === method && each.url === '/api/preferences',
    ) as TestRequest;

  const loads = () => request('GET');

  const saves = () => request('PUT');

  const lost = () => saves().error(new ProgressEvent('error'));

  const messages = () => TestBed.inject(Messages).messages();

  const press = (label: string) => TestBed.inject(Messages).press(messages()[0].id, label);

  const singleKeys = () => TestBed.inject(Shortcuts).singleKeys();

  it('takes over what another device set, at the next look', () => {
    TestBed.inject(SharedLook).lookNow();
    loads().flush({ ...STORED, single_keys: false, keep_messages: true });

    expect(singleKeys()).toBe(false);
    expect(TestBed.inject(Messages).keepUntilClosed()).toBe(true);
  });

  it('shows a choice at once and sends only what changed', async () => {
    const saved = settings.change({ theme: 'light' });

    expect(settings.values().theme).toBe('light');

    const save = saves();

    expect(save.request.body).toEqual({ theme: 'light' });

    save.flush({ ...STORED, theme: 'light' });

    expect(await saved).toBe(true);
  });

  it('sends two quick choices one after the other, and the later one holds', () => {
    settings.change({ single_keys: false });
    settings.change({ single_keys: true });
    settings.change({ theme: 'light' });

    const first = saves();

    expect(settings.values()).toMatchObject({ single_keys: true, theme: 'light' });

    first.flush({ ...STORED, single_keys: false });

    const second = saves();

    expect(second.request.body).toEqual({ single_keys: true, theme: 'light' });
    expect(settings.values().single_keys).toBe(true);

    second.flush({ ...STORED, theme: 'light' });
    server.expectNone('/api/preferences');
  });

  it('names the colours when they weren’t saved', () => {
    void settings.change({ theme: 'light' });
    saves().flush({ code: 'internal_error' }, { status: 500, statusText: 'x' });
    loads().flush(STORED);

    expect(messages()[0].text).toBe('Your colours weren’t saved.');
  });

  it('ignores an answer to a look that was sent before the save', () => {
    TestBed.inject(SharedLook).lookNow();

    const look = loads();

    settings.change({ theme: 'light' });
    saves().flush({ ...STORED, theme: 'light' });
    look.flush(STORED);

    expect(settings.values().theme).toBe('light');
  });

  it('turns back a refused choice and says so', async () => {
    const saved = settings.change({ single_keys: false });

    saves().flush({}, { status: 500, statusText: 'x' });
    loads().flush(STORED);

    expect(await saved).toBe(false);
    expect(singleKeys()).toBe(true);
    expect(messages()[0].text).toBe('Your choice wasn’t saved.');
  });

  it('repeats the very same request after a lost answer', () => {
    settings.change({ theme: 'light' });

    const first = saves();

    first.error(new ProgressEvent('error'));
    loads().flush(STORED);
    press('Try again');

    const second = saves();
    const number = (each: TestRequest) => each.request.headers.get('X-Request-Number');

    expect(number(second)).toBe(number(first));
    second.flush({ ...STORED, theme: 'light' });
    expect(settings.values().theme).toBe('light');
  });

  it('takes only its own choice from the kept answer of a repeat, then looks', () => {
    settings.change({ theme: 'light' });
    lost();
    loads().flush(STORED);
    settings.change({ single_keys: false });
    saves().flush({ ...STORED, theme: 'light', single_keys: false });
    press('Try again');
    // As the server answered the first try, before the keys were turned off.
    saves().flush({ ...STORED, theme: 'light' });

    expect(settings.values()).toMatchObject({ theme: 'light', single_keys: false });
    expect(singleKeys()).toBe(false);

    loads().flush({ ...STORED, theme: 'light', single_keys: false, pdf_fit: 'page' });
    expect(settings.values().pdf_fit).toBe('page');
  });

  it('does not offer an older choice again once a newer one was made', () => {
    settings.change({ theme: 'light' });
    lost();
    loads().flush(STORED);
    settings.change({ theme: 'system' });

    expect(messages()).toEqual([]);
  });

  it('says that it was saved when only the answer is lost', async () => {
    const saved = settings.change({ theme: 'light' });

    saves().flush({ code: 'request_saved' }, { status: 409, statusText: 'x' });
    loads().flush({ ...STORED, theme: 'light' });

    expect(await saved).toBe(true);
    expect(settings.values().theme).toBe('light');
    expect(messages()[0]).toMatchObject({ kind: 'worked', actions: [] });
  });

  it('sends nothing by itself after being signed out during a save', async () => {
    settings.change({ theme: 'light' });

    const second = settings.change({ single_keys: false });

    saves().flush({}, { status: 401, statusText: 'x' });
    loads().flush({}, { status: 401, statusText: 'x' });

    expect(await second).toBe(false);
    server.expectNone('/api/preferences');
    expect(TestBed.inject(SessionState).signedOut()).toBe(true);

    press('Try again');

    expect(saves().request.body).toEqual({ theme: 'light', single_keys: false });
  });

  it('sends nothing more after signing out by hand', async () => {
    settings.change({ theme: 'light' });

    const second = settings.change({ single_keys: false });
    const first = saves();

    TestBed.inject(SessionState).end();
    TestBed.tick();
    first.flush({ ...STORED, theme: 'light' });

    expect(await second).toBe(false);
    server.expectNone('/api/preferences');
  });
});
