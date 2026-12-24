import { CUSTOM_ELEMENTS_SCHEMA, Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { Subject } from 'rxjs';

import { Selecting } from '../../core/navigation/selecting';
import { Dialog } from '../layers/dialog';
import { MOST_AT_ONCE, SelectableItem, createSelection } from './selection';

const items = (count: number): SelectableItem[] =>
  Array.from({ length: count }, (_, index) => ({ id: `item-${index}`, kind: 'video' }));

@Component({ template: '' })
class Host {
  readonly items = signal(items(5));

  readonly selection = createSelection({ items: this.items });
}

@Component({
  imports: [Dialog],
  template: `
    <main>
      <h1>Saved</h1>

      @for (item of items(); track item.id) {
        <button type="button" [id]="item.id">{{ item.id }}</button>
      }
    </main>

    @if (selection.active()) {
      <app-selection-bar>
        <button id="action" type="button">Fix game…</button>
      </app-selection-bar>
    }

    @if (dialog()) {
      <app-dialog heading="Fix game" (closed)="dialog.set(false)" />
    }
  `,
  schemas: [CUSTOM_ELEMENTS_SCHEMA],
})
class ListPage extends Host {
  readonly dialog = signal(false);
}

describe('createSelection', () => {
  function host() {
    return TestBed.createComponent(Host);
  }

  const press = (key: string, more: KeyboardEventInit = {}) =>
    document.body.dispatchEvent(
      new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...more }),
    );

  it('ticks with Ctrl A, ends with Esc and tells the frame', () => {
    const { selection, items: list } = host().componentInstance;

    selection.start(list()[1]);
    expect(selection.all()).toBe('mixed');
    expect(TestBed.inject(Selecting).active()).toBe(true);

    press('a', { ctrlKey: true });
    expect(selection.ticked().length).toBe(5);
    expect(selection.all()).toBe(true);

    press('Escape');
    expect(selection.active()).toBe(false);
    expect(selection.ticked()).toEqual([]);
    expect(TestBed.inject(Selecting).active()).toBe(false);
  });

  it('extends from the last tick', () => {
    const { selection, items: list } = host().componentInstance;

    selection.toggle(list()[3]);
    selection.extendTo(list()[1]);

    expect(selection.ticked().map((item) => item.id)).toEqual(['item-3', 'item-1', 'item-2']);
  });

  it('stops at the most at once, keeping what was ticked', () => {
    const fixture = host();
    const { selection, items: list } = fixture.componentInstance;

    list.set(items(MOST_AT_ONCE + 20));
    selection.start(list()[MOST_AT_ONCE + 10]);

    expect(selection.allLabel()).toBe('Select the first 500');

    selection.selectAll();

    expect(selection.ticked().length).toBe(MOST_AT_ONCE);
    expect(selection.isTicked(`item-${MOST_AT_ONCE + 10}`)).toBe(true);

    selection.toggle(list()[MOST_AT_ONCE + 1]);

    expect(selection.isTicked(`item-${MOST_AT_ONCE + 1}`)).toBe(false);
    expect(selection.tooMany()).toBe(true);
  });

  it('drops what a filter took out of the list', () => {
    const { selection, items: list } = host().componentInstance;

    selection.selectAll();
    selection.retain(new Set([list()[0].id]));

    expect(selection.ticked().length).toBe(1);
  });

  it('selects all of what is loaded without a way to fetch the rest', () => {
    TestBed.runInInjectionContext(() => {
      const selection = createSelection({ items: signal(items(5)), total: signal(312) });

      selection.start();

      expect(selection.allLabel()).toBe('Select all 5');

      selection.toggleAll();
      expect(selection.all()).toBe(true);

      selection.toggleAll();
      expect(selection.ticked()).toEqual([]);
    });
  });

  it('drops a late answer of Select all after Done or a filter', () => {
    const answers: Subject<SelectableItem[]>[] = [];
    const selection = TestBed.runInInjectionContext(() =>
      createSelection({
        items: signal(items(2)),
        total: signal(9),
        fetchFirst: () => {
          answers.push(new Subject());

          return answers.at(-1)!;
        },
      }),
    );

    selection.selectAll();
    expect(selection.selectingAll()).toBe(true);
    selection.done();
    selection.start(items(1)[0]);
    answers[0].next(items(9));

    expect(selection.ticked()).toHaveLength(1);

    selection.selectAll();
    selection.retain(new Set(['item-0']));
    answers[1].next(items(9));

    expect(selection.ticked()).toHaveLength(1);
    expect(selection.selectingAll()).toBe(false);
  });

  it('keeps the ticks while an action is saved', () => {
    const { selection, items: list } = host().componentInstance;

    selection.start(list()[0]);
    selection.setWorking(true);

    press('Escape');
    press('a', { ctrlKey: true });
    selection.toggle(list()[0]);
    selection.extendTo(list()[3]);
    selection.done();

    expect(selection.active()).toBe(true);
    expect(selection.ticked().map((item) => item.id)).toEqual(['item-0']);
  });

  describe('the focus after it ends', () => {
    function page() {
      const fixture = TestBed.createComponent(ListPage);
      const element = fixture.nativeElement as HTMLElement;

      document.body.append(element);
      fixture.detectChanges();

      return { fixture, page: fixture.componentInstance, element };
    }

    const drawn = () => new Promise((resolve) => setTimeout(resolve, 50));

    it('is on the item that had it last', async () => {
      const { fixture, page: list, element } = page();

      list.selection.start(list.items()[1]);
      fixture.detectChanges();
      element.querySelector<HTMLElement>('#item-1')!.focus();
      element.querySelector<HTMLElement>('#action')!.focus();
      list.selection.done();
      await drawn();

      expect(document.activeElement?.id).toBe('item-1');
      element.remove();
    });

    it('is on the title when that item left the list', async () => {
      const { page: list, element } = page();

      element.querySelector<HTMLElement>('#item-1')!.focus();
      list.selection.start(list.items()[1]);
      list.items.set(list.items().slice(2));
      list.selection.done();
      await drawn();

      expect(document.activeElement?.tagName).toBe('H1');
      element.remove();
    });

    it('is on the item after a dialog that the bar opened', async () => {
      const { fixture, page: list, element } = page();

      element.querySelector<HTMLElement>('#item-1')!.focus();
      list.selection.start(list.items()[1]);
      fixture.detectChanges();
      element.querySelector<HTMLElement>('#action')!.focus();
      list.dialog.set(true);
      fixture.detectChanges();
      await drawn();

      list.selection.done();
      list.dialog.set(false);
      await drawn();

      expect(document.activeElement?.id).toBe('item-1');
      element.remove();
    });
  });

  it('unticks what the list took off the screen, but not while an action is saved', () => {
    const dropped = signal<ReadonlySet<string>>(new Set());
    const selection = TestBed.runInInjectionContext(() =>
      createSelection({ items: signal(items(5)), dropped }),
    );

    selection.selectAll();
    selection.setWorking(true);
    dropped.set(new Set(['item-1']));
    TestBed.tick();
    expect(selection.ticked()).toHaveLength(5);

    selection.setWorking(false);
    TestBed.tick();
    expect(selection.ticked().map((item) => item.id)).not.toContain('item-1');
    expect(selection.ticked()).toHaveLength(4);
  });

  it('knows the ticked items as they are now, and forgets the limit after a filter', () => {
    const { selection, items: list } = host().componentInstance;

    list.set(items(MOST_AT_ONCE + 1));
    selection.selectAll();
    list.set([{ ...list()[0], away: true }]);

    expect(selection.ticked()[0].away).toBe(true);

    selection.retain(new Set(['item-0']));

    expect(selection.tooMany()).toBe(false);
  });

  it('starts a range at a first Shift click', () => {
    const { selection, items: list } = host().componentInstance;

    selection.start();
    selection.extendTo(list()[1]);
    selection.extendTo(list()[3]);

    expect(selection.ticked().map((item) => item.id)).toEqual(['item-1', 'item-2', 'item-3']);
  });

  it('ends when the page is left', () => {
    const fixture = host();

    fixture.componentInstance.selection.start();
    fixture.destroy();

    expect(TestBed.inject(Selecting).active()).toBe(false);
  });
});
