import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { WindowSize } from '../../core/navigation/window-size';
import { Dialog } from './dialog';
import { Menus } from './menus';

@Component({
  imports: [Dialog],
  template: `
    <button type="button" id="opener">Open</button>

    @if (open()) {
      <app-dialog
        heading="Rename game"
        [dirty]="dirty()"
        [busy]="busy()"
        (closed)="open.set(false)"
      >
        <img pinned alt="" />
        <input />
      </app-dialog>
    }
  `,
})
class Host {
  readonly open = signal(false);
  readonly dirty = signal(false);
  readonly busy = signal(false);
}

/** What jsdom leaves out: the browser moves the focus when a dialog opens and closes. */
function actAsBrowser(): void {
  const { prototype } = HTMLDialogElement;
  let focusedBefore: HTMLElement | null = null;

  prototype.showModal = function () {
    if (this.open) {
      throw new DOMException('It is open', 'InvalidStateError');
    }

    focusedBefore = document.activeElement as HTMLElement | null;
    this.setAttribute('open', '');
    this.querySelector('button')?.focus();
  };
  prototype.close = function () {
    this.removeAttribute('open');
    focusedBefore?.focus();
    this.dispatchEvent(new Event('close'));
  };
}

describe('Dialog', () => {
  async function opened() {
    const fixture = TestBed.createComponent(Host);
    const element = fixture.nativeElement as HTMLElement;

    document.body.append(element);
    element.querySelector<HTMLButtonElement>('#opener')?.focus();
    fixture.componentInstance.open.set(true);
    await fixture.whenStable();

    const escape = async () => {
      element
        .querySelector('dialog')
        ?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }));
      await fixture.whenStable();
    };

    return { fixture, element, escape };
  }

  afterEach(() => {
    document.body.innerHTML = '';
    vi.unstubAllGlobals();
    Reflect.deleteProperty(HTMLDialogElement.prototype, 'showModal');
    Reflect.deleteProperty(HTMLDialogElement.prototype, 'close');
  });

  it('starts in the first field and gives the focus back to what opened it', async () => {
    const { fixture, element, escape } = await opened();

    expect(document.activeElement).toBe(element.querySelector('input'));

    await escape();
    await fixture.whenStable();

    expect(element.querySelector('dialog')).toBeNull();
    expect(document.activeElement).toBe(element.querySelector('#opener'));
  });

  it('asks before it throws typed text away, and keeps the text when editing goes on', async () => {
    const { fixture, element, escape } = await opened();
    const field = element.querySelector('input') as HTMLInputElement;

    field.value = 'typed';
    fixture.componentInstance.dirty.set(true);
    await fixture.whenStable();
    await escape();

    expect(fixture.componentInstance.open()).toBe(true);
    expect(element.querySelector('[data-keep]')).not.toBeNull();

    await escape();

    expect(element.querySelector('[data-keep]')).toBeNull();
    expect(element.querySelector('input')?.value).toBe('typed');
  });

  it('cannot be closed while it saves', async () => {
    const { fixture, escape } = await opened();

    fixture.componentInstance.busy.set(true);
    await fixture.whenStable();
    await escape();

    expect(fixture.componentInstance.open()).toBe(true);
  });

  describe('closed by the browser itself', () => {
    beforeEach(() => actAsBrowser());

    async function openedByBrowser() {
      const { fixture, element } = await opened();

      /** Back on Android a second time: `cancel` can't be stopped, or doesn't come at all. */
      const closeByBrowser = async ({ withCancel = false } = {}) => {
        const box = element.querySelector('dialog')!;

        if (withCancel) {
          box.dispatchEvent(new Event('cancel', { cancelable: false }));
        }

        box.close();
        await fixture.whenStable();
      };

      return { fixture, page: fixture.componentInstance, element, closeByBrowser };
    }

    it('tells the page, gives the focus back and can be opened again', async () => {
      const { fixture, page, element, closeByBrowser } = await openedByBrowser();

      await closeByBrowser();
      await fixture.whenStable();

      expect(page.open()).toBe(false);
      expect(document.activeElement).toBe(element.querySelector('#opener'));

      page.open.set(true);
      await fixture.whenStable();

      expect(element.querySelector('dialog')?.open).toBe(true);
    });

    it.each([{ withCancel: true }, { withCancel: false }])(
      'asks about typed text, and goes on editing the next time, $withCancel',
      async (how) => {
        const { fixture, page, element, closeByBrowser } = await openedByBrowser();
        const field = element.querySelector('input')!;

        field.value = 'typed';
        page.dirty.set(true);
        await fixture.whenStable();
        await closeByBrowser(how);

        expect(page.open()).toBe(true);
        expect(element.querySelector('dialog')?.open).toBe(true);
        expect(document.activeElement).toBe(element.querySelector('[data-keep]'));

        await closeByBrowser(how);

        expect(element.querySelector('dialog')?.open).toBe(true);
        expect(element.querySelector('[data-keep]')).toBeNull();
        expect(document.activeElement).toBe(field);
        expect(field.value).toBe('typed');
      },
    );

    it('stays while it saves, with the focus where it was', async () => {
      const { fixture, page, element, closeByBrowser } = await openedByBrowser();

      page.busy.set(true);
      await fixture.whenStable();
      await closeByBrowser({ withCancel: true });

      expect(page.open()).toBe(true);
      expect(element.querySelector('dialog')?.open).toBe(true);
      expect(document.activeElement).toBe(element.querySelector('input'));
    });

    it('only closes a menu that is open on it', async () => {
      const { page, element, closeByBrowser } = await openedByBrowser();
      const anchor = element.querySelector('input')!;

      void TestBed.inject(Menus).open({ title: 'More', anchor, items: [] });
      await closeByBrowser();

      expect(TestBed.inject(Menus).current()).toBeNull();
      expect(page.open()).toBe(true);
      expect(element.querySelector('dialog')?.open).toBe(true);
      expect(document.activeElement).toBe(anchor);
    });

    it('stops the first close request and asks', async () => {
      const { fixture, page, element } = await openedByBrowser();
      const request = new Event('cancel', { cancelable: true });

      page.dirty.set(true);
      await fixture.whenStable();
      element.querySelector('dialog')!.dispatchEvent(request);
      await fixture.whenStable();

      expect(request.defaultPrevented).toBe(true);
      expect(element.querySelector('[data-keep]')).not.toBeNull();
    });
  });

  it('gives the room of the picture to the fields above the keyboard of a small phone', async () => {
    const visible = Object.assign(new EventTarget(), { scale: 1, height: 667, offsetTop: 0 });

    vi.stubGlobal('innerHeight', 667);
    vi.stubGlobal('visualViewport', visible);
    TestBed.configureTestingModule({
      providers: [{ provide: WindowSize, useValue: { phone: () => true } }],
    });

    const { fixture, element } = await opened();
    const isHidden = () => element.querySelector('img')!.closest('[hidden]') !== null;
    const setKeyboard = async (height: number) => {
      visible.height = 667 - height;
      visible.dispatchEvent(new Event('resize'));
      await fixture.whenStable();
    };

    expect(isHidden()).toBe(false);

    await setKeyboard(260);
    expect(isHidden()).toBe(true);

    await setKeyboard(0);
    expect(isHidden()).toBe(false);
  });
});
