/**
 * The dialogs that several pages open: a page calls `open(...)` and gets an answer, and
 * `app-shared-dialog-outlet` in the frame draws the dialog.
 */

import {
  DestroyRef,
  Injectable,
  InputSignal,
  Injector,
  OutputEmitterRef,
  Type,
  afterNextRender,
  inject,
  signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router } from '@angular/router';

import { ERROR_TEXT } from '../../core/format/errors';
import { Messages } from '../../core/messages/messages';

/** What a dialog component of this form has. */
export interface DialogPart<Request, Result> {
  readonly request: InputSignal<Request>;

  /** Null: closed without a change. Emitted once; the outlet then takes the dialog away. */
  readonly answered: OutputEmitterRef<Result | null>;
}

export interface OpenDialog {
  part: Type<unknown>;
  request: unknown;
  resolve: (result: unknown) => void;
}

/** The dialogs that are open, the lowest first. */
@Injectable({ providedIn: 'root' })
export class SharedDialogStack {
  private readonly router = inject(Router);

  private readonly injector = inject(Injector);

  private readonly dialogs = signal<OpenDialog[]>([]);

  readonly open = this.dialogs.asReadonly();

  /** The path of the page on screen; other filters on it are not another page. */
  private shownPath = this.router.navigated ? pathOf(this.router.url) : null;

  /** Counts the pages that came on screen, to tell whether the owner has left one. */
  private pages = 0;

  constructor() {
    const stopped = inject(DestroyRef);

    this.router.events.pipe(takeUntilDestroyed(stopped)).subscribe((event) => {
      if (event instanceof NavigationEnd) {
        this.arrive(pathOf(event.urlAfterRedirects));
      }
    });
  }

  get page(): number {
    return this.pages;
  }

  show<Request, Result>(
    part: Type<DialogPart<Request, Result>>,
    request: Request,
  ): Promise<Result | null> {
    return new Promise((resolve) => {
      const dialog: OpenDialog = { part, request, resolve: resolve as OpenDialog['resolve'] };

      this.dialogs.update((all) => [...all, dialog]);
    });
  }

  /** Only the first answer of a dialog counts. */
  answer(dialog: OpenDialog, result: unknown): void {
    if (!this.dialogs().includes(dialog)) {
      return;
    }

    this.dialogs.update((all) => all.filter((each) => each !== dialog));

    // After the dialog has left and given the focus back, so that the page can move it elsewhere.
    afterNextRender(() => dialog.resolve(result), { injector: this.injector });
  }

  private arrive(path: string): void {
    const isAnotherPage = this.shownPath !== null && path !== this.shownPath;

    this.shownPath = path;

    if (isAnotherPage) {
      this.pages += 1;

      // The top one first.
      [...this.dialogs()].reverse().forEach((dialog) => this.answer(dialog, null));
    }
  }
}

export abstract class SharedDialog<Request, Result> {
  /** Null until the slice that owns the dialog has built it. */
  protected abstract readonly load: (() => Promise<Type<DialogPart<Request, Result>>>) | null;

  private readonly stack = inject(SharedDialogStack);

  private readonly messages = inject(Messages);

  private isAsked = false;

  get isBuilt(): boolean {
    return this.load !== null;
  }

  /**
   * Null when it was closed without a change, or isn't built. Also null for a second press while
   * this dialog is still on its way or open.
   */
  async open(request: Request): Promise<Result | null> {
    if (!this.load || this.isAsked) {
      return null;
    }

    this.isAsked = true;

    try {
      return await this.loadAndShow(this.load, request);
    } finally {
      this.isAsked = false;
    }
  }

  private async loadAndShow(
    load: () => Promise<Type<DialogPart<Request, Result>>>,
    request: Request,
  ): Promise<Result | null> {
    const page = this.stack.page;
    let part: Type<DialogPart<Request, Result>>;

    try {
      part = await load();
    } catch {
      if (page === this.stack.page) {
        // ASSUMPTION(S-8): the boards have no words for a dialog whose code doesn't load.
        this.messages.failed(ERROR_TEXT.partFailed('This dialog'), {
          retry: () => void this.open(request),
          subject: 'shared dialog',
        });
      }

      return null;
    }

    return page === this.stack.page ? this.stack.show(part, request) : null;
  }
}

function pathOf(url: string): string {
  return url.split(/[?#]/)[0];
}
