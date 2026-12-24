import { BrowserPlatformLocation, LocationStrategy, PlatformLocation } from '@angular/common';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { ApplicationRef, Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, RouterOutlet, provideRouter } from '@angular/router';

import { addresses } from '../../core/addresses/addresses';
import { PageLocation } from '../../core/navigation/page-location';
import { WindowSize } from '../../core/navigation/window-size';
import { DetailsPanel } from './details-panel';
import { DetailsSubject } from './subject';

const folder = addresses.folder('recordings');

const subject: DetailsSubject = {
  id: 'r13',
  name: 'Session 13.mp4',
  kind: 'video',
  states: [],
  stillSrc: '',
  contentId: 'c13',
  lengthMs: 9_000_000,
  sizeBytes: 100,
  folder: { source: 'Recordings', path: '2025/minecraft', link: folder },
  menu: [],
};

@Component({
  imports: [DetailsPanel],
  template: `
    @if (open) {
      <app-details-panel [subject]="subject" (closed)="open = false" />
    }
  `,
})
class ListPage {
  protected readonly subject = subject;

  protected open = true;
}

@Component({ template: '' })
class Folder {}

@Component({ imports: [RouterOutlet], template: '<router-outlet />' })
class App {}

/** Enough for a step of the browser and the router's timer. */
function settled(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 80));
}

describe('DetailsPanel on the phone', () => {
  afterEach(() => (document.body.innerHTML = ''));

  it('opens a folder that is still loading, though the page removes the sheet meanwhile', async () => {
    let load!: () => void;
    const slowFolder = new Promise<typeof Folder>((resolve) => (load = () => resolve(Folder)));

    TestBed.configureTestingModule({
      providers: [
        { provide: PlatformLocation, useClass: BrowserPlatformLocation },
        { provide: LocationStrategy, useClass: PageLocation },
        { provide: WindowSize, useValue: { phone: signal(true), wide: signal(false) } },
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([
          { path: 'list', component: ListPage },
          { path: '**', loadComponent: () => slowFolder },
        ]),
      ],
    });

    const router = TestBed.inject(Router);
    const host = document.body.appendChild(document.createElement('div'));

    history.pushState(null, '', '/list');
    TestBed.inject(ApplicationRef).bootstrap(App, host);
    await settled();

    const href = router.serializeUrl(
      router.createUrlTree(folder.commands, { queryParams: folder.queryParams }),
    );

    // Without a base element the address in the link is a whole one.
    host.querySelector<HTMLAnchorElement>(`a[href$="${href}"]`)!.click();
    await settled();

    expect(host.querySelector('app-dialog')).toBeNull();

    load();
    await settled();

    expect(router.url).toBe(href);
    expect(location.pathname + location.search).toBe(href);
  });
});
