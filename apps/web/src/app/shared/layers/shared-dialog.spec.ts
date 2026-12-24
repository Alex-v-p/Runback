import { ChangeDetectionStrategy, Component, Injectable, Type, input, output } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { Messages } from '../../core/messages/messages';
import { Dialog } from './dialog';
import { DialogPart, SharedDialog } from './shared-dialog';
import { SharedDialogOutlet } from './shared-dialog-outlet';

@Component({
  imports: [Dialog],
  template: `
    <app-dialog [heading]="request()" (closed)="answered.emit(null)">
      <ng-container buttons>
        <button type="button" [id]="request()">OK</button>
      </ng-container>
    </app-dialog>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
class TestDialog {
  readonly request = input.required<string>();

  readonly answered = output<string | null>();

  constructor() {
    parts.push(this);
  }
}

let parts: TestDialog[];
let failsToLoad: boolean;

/** Holds the code back until it is let through. */
let arrives: Promise<unknown>;

const loadTestDialog = async (): Promise<Type<DialogPart<string, string>>> => {
  await arrives;

  if (failsToLoad) {
    throw new Error('offline');
  }

  return TestDialog;
};

@Injectable({ providedIn: 'root' })
class Lower extends SharedDialog<string, string> {
  protected override readonly load = loadTestDialog;
}

@Injectable({ providedIn: 'root' })
class Upper extends SharedDialog<string, string> {
  protected override readonly load = loadTestDialog;
}

@Injectable({ providedIn: 'root' })
class NotBuilt extends SharedDialog<string, string> {
  protected override readonly load = null;
}

@Component({ template: '', changeDetection: ChangeDetectionStrategy.OnPush })
class Page {}

describe('SharedDialog', () => {
  let outlet: ComponentFixture<SharedDialogOutlet>;
  let opener: HTMLButtonElement;

  const settle = async () => {
    await new Promise((resolve) => setTimeout(resolve));
    await outlet.whenStable();
  };

  const headings = () =>
    [...outlet.nativeElement.querySelectorAll('h2')].map((h2) => h2.textContent.trim());

  beforeEach(async () => {
    parts = [];
    failsToLoad = false;
    arrives = Promise.resolve();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([
          { path: 'games', component: Page },
          { path: 'saved', component: Page },
        ]),
      ],
    });
    await TestBed.inject(Router).navigateByUrl('/games');

    outlet = TestBed.createComponent(SharedDialogOutlet);
    document.body.append(outlet.nativeElement);

    opener = document.createElement('button');
    document.body.append(opener);
    opener.focus();
  });

  afterEach(() => {
    outlet.nativeElement.remove();
    opener.remove();
  });

  it('answers once, takes the dialog away and then lets the page move the focus', async () => {
    const elsewhere = document.createElement('button');
    document.body.append(elsewhere);

    const results: (string | null)[] = [];
    const done = TestBed.inject(Lower)
      .open('first')
      .then((result) => {
        results.push(result);
        elsewhere.focus();
      });

    await settle();
    expect(headings()).toEqual(['first']);

    parts[0].answered.emit('saved');
    parts[0].answered.emit('again');
    await done;
    await settle();

    expect(results).toEqual(['saved']);
    expect(headings()).toEqual([]);
    expect(document.activeElement).toBe(elsewhere);

    elsewhere.remove();
  });

  it('gives the focus back from a second dialog to the first', async () => {
    void TestBed.inject(Lower).open('first');
    await settle();

    const inFirst = document.getElementById('first')!;
    inFirst.focus();

    void TestBed.inject(Upper).open('second');
    await settle();
    expect(headings()).toEqual(['first', 'second']);

    parts[1].answered.emit(null);
    await settle();

    expect(headings()).toEqual(['first']);
    expect(document.activeElement).toBe(inFirst);
  });

  it('opens one dialog for two presses', async () => {
    const dialog = TestBed.inject(Lower);

    void dialog.open('first');
    const second = dialog.open('first');
    await settle();

    expect(headings()).toEqual(['first']);
    expect(await second).toBeNull();
  });

  it('closes with null when another page comes, but not for other filters', async () => {
    const results: (string | null)[] = [];
    void TestBed.inject(Lower)
      .open('first')
      .then((result) => results.push(result));
    await settle();

    await TestBed.inject(Router).navigateByUrl('/games?q=rain');
    await settle();
    expect(headings()).toEqual(['first']);

    await TestBed.inject(Router).navigateByUrl('/saved');
    await settle();

    expect(headings()).toEqual([]);
    expect(results).toEqual([null]);
  });

  it('opens nothing when the owner left the page while the code loaded', async () => {
    let letThrough = () => {};
    arrives = new Promise<void>((resolve) => (letThrough = resolve));

    const result = TestBed.inject(Lower).open('first');
    await TestBed.inject(Router).navigateByUrl('/saved');
    letThrough();

    expect(await result).toBeNull();
    await settle();
    expect(parts).toEqual([]);
  });

  it('answers null and says so when the code does not load, with Try again', async () => {
    failsToLoad = true;

    expect(await TestBed.inject(Lower).open('first')).toBeNull();

    const messages = TestBed.inject(Messages);
    const [message] = messages.messages();
    expect(message.actions.map((action) => action.label)).toEqual(['Try again']);

    failsToLoad = false;
    messages.press(message.id, 'Try again');
    await settle();

    expect(headings()).toEqual(['first']);
  });

  it('answers null and draws nothing while it is not built', async () => {
    const dialog = TestBed.inject(NotBuilt);

    expect(dialog.isBuilt).toBe(false);
    expect(await dialog.open('first')).toBeNull();

    await settle();
    expect(headings()).toEqual([]);
  });
});
