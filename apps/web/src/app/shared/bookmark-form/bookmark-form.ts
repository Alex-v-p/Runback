import { NgTemplateOutlet } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  OnInit,
  computed,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { Router } from '@angular/router';
import { tap } from 'rxjs';

import type { Address } from '../../core/addresses/addresses';
import { ApiClient } from '../../core/api/api-client';
import { ApiError } from '../../core/api/api-error';
import type { components } from '../../core/api/generated/schema';
import { UNREACHABLE_REASON } from '../../core/availability/reasons';
import { Drafts } from '../../core/drafts/drafts';
import { formatPosition } from '../../core/format/durations';
import { WindowSize } from '../../core/navigation/window-size';
import { ServerStatus } from '../../core/server/server-status';
import { BookmarkActions } from '../flows/bookmark-actions';
import { Dialog } from '../layers/dialog';
import { createDialogSave } from '../layers/dialog-save';
import type { MenuItem } from '../layers/menus';
import { MenuFor } from '../layers/menu-for';
import { SaveFailedLine } from '../layers/save-failed-line';
import { UnsavedChanges } from '../layers/unsaved';
import { Button } from '../ui/button';
import { Field } from '../ui/field';
import { Icon } from '../ui/icon';
import {
  BookmarkSubject,
  LibraryBookmark,
  formFileLine,
  formHeading,
  newBookmarkBody,
} from './subject';

type BookmarkChange = components['schemas']['BookmarkChange'];

interface Text {
  title: string;
  note: string;
}

const UNSAVED_LINE = 'The changes to this bookmark are not saved.';

const REMOVED_ELSEWHERE = 'This bookmark was removed on another device.';

/**
 * The one form of a bookmark, for a second, a page or a whole file. As a dialog it lies over the
 * page and fills the phone; `inline` stands it beside the video. It takes one bookmark: a page that
 * turns to another makes a new form.
 */
@Component({
  selector: 'app-bookmark-form',
  imports: [Button, Dialog, Field, Icon, MenuFor, NgTemplateOutlet, SaveFailedLine],
  templateUrl: './bookmark-form.html',
  host: {
    class: 'block',
    '(keydown.escape)': 'onEscape($event)',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class BookmarkForm implements OnInit {
  readonly subject = input.required<BookmarkSubject>();

  readonly inline = input(false);

  /** "Play from here" or "Open", which leads to the file. */
  readonly link = input<Address | null>(null);

  /** Behind the three dots. */
  readonly menu = input<MenuItem[]>([]);

  /** Other bookmarks have no name. */
  readonly hasNext = input(false);

  readonly menuChosen = output<string>();

  readonly saved = output<LibraryBookmark>();

  /** "Save and name the next", after it saved or had nothing to save. */
  readonly next = output<void>();

  readonly closed = output<void>();

  private readonly api = inject(ApiClient);

  private readonly drafts = inject(Drafts);

  private readonly unsavedChanges = inject(UnsavedChanges);

  private readonly actions = inject(BookmarkActions);

  private readonly serverStatus = inject(ServerStatus);

  protected readonly router = inject(Router);

  protected readonly phone = inject(WindowSize).phone;

  private readonly dialog = viewChild(Dialog);

  protected readonly title = signal('');

  protected readonly note = signal('');

  /** What the server has. */
  private readonly stored = signal<Text>({ title: '', note: '' });

  /** Null until it exists, and again once it was removed elsewhere. */
  private readonly id = signal<string | null>(null);

  protected readonly removedElsewhere = signal(false);

  private thenNext = false;

  private sent: Text = { title: '', note: '' };

  protected readonly unsavedLine = UNSAVED_LINE;

  protected readonly heading = computed(() => formHeading(this.subject()));

  protected readonly fileLine = computed(() => formFileLine(this.subject()));

  protected readonly time = computed(() => formatPosition(this.subject().positionMs ?? 0));

  protected readonly dirty = computed(
    () => this.title() !== this.stored().title || this.note() !== this.stored().note,
  );

  protected readonly tooLong = computed(
    () => Array.from(this.title()).length > 200 || Array.from(this.note()).length > 10_000,
  );

  protected readonly exists = computed(() => this.id() !== null);

  /** Nothing to save: an existing one that is unchanged, or a text that is too long. */
  protected readonly nothingToSave = computed(
    () => this.tooLong() || (this.exists() && !this.dirty()),
  );

  protected readonly save = createDialogSave<BookmarkChange>({
    send: (context) => {
      const id = this.id();
      const text = { title: this.title(), note: this.note() };

      this.sent = text;

      const request =
        id === null
          ? this.api.post<BookmarkChange>(
              '/library/bookmarks',
              newBookmarkBody(this.subject(), text.title, text.note),
              context,
            )
          : this.api.patch<BookmarkChange>(
              `/library/bookmarks/${id}`,
              { title: text.title || null, note: text.note || null },
              context,
            );

      return request.pipe(tap({ error: (error: unknown) => this.noteRemoval(error) }));
    },
    what: 'Your bookmark',
    detail: () => 'Runback couldn’t save this bookmark.',
    label: 'Save',
    saved: ({ bookmark }) => this.onSaved(bookmark),
  });

  protected readonly unreachable = computed(() =>
    this.serverStatus.isAway() ? UNREACHABLE_REASON : '',
  );

  protected readonly line = computed(() =>
    this.removedElsewhere() ? REMOVED_ELSEWHERE : this.save.line(),
  );

  protected readonly mainLabel = computed(() =>
    this.removedElsewhere() ? 'Save as new' : this.save.label(),
  );

  constructor() {
    const stop = this.unsavedChanges.register(() =>
      this.dirty() ? { line: UNSAVED_LINE, discard: () => this.discard() } : null,
    );

    inject(DestroyRef).onDestroy(stop);
  }

  ngOnInit(): void {
    const { id, title, note } = this.subject();
    const stored = { title: title ?? '', note: note ?? '' };
    const draft = this.drafts.read(this.draftKey());

    this.id.set(id);
    this.stored.set(stored);
    this.title.set(draft?.fields['title'] ?? stored.title);
    this.note.set(draft?.fields['note'] ?? stored.note);
  }

  protected typed(field: 'title' | 'note', value: string): void {
    (field === 'title' ? this.title : this.note).set(value);
    this.save.changed();
    this.keepDraft();
  }

  protected press(thenNext = false): void {
    if (this.save.busy()) {
      return;
    }

    this.thenNext = thenNext;

    // With nothing changed, naming the next one skips this one.
    if (this.nothingToSave()) {
      if (thenNext && !this.tooLong()) {
        this.next.emit();
      }

      return;
    }

    this.save.run();
  }

  /** Cancel and the cross. */
  protected async cancel(): Promise<void> {
    const dialog = this.dialog();

    if (dialog) {
      // The dialog asks about what was typed, then says `closed`.
      dialog.requestClose();
    } else if (!this.save.busy() && (await this.unsavedChanges.mayLeave())) {
      this.close();
    }
  }

  /** The dialog closed: at once, or after "Leave". */
  protected close(): void {
    this.discard();
    this.closed.emit();
  }

  protected onEscape(event: Event): void {
    if (this.inline()) {
      event.preventDefault();
      void this.cancel();
    }
  }

  /** "Play from here" leaves the form, so it asks first. */
  protected async follow(event: Event, link: Address): Promise<void> {
    event.preventDefault();

    if (await this.unsavedChanges.mayLeave()) {
      this.closed.emit();
      await this.router.navigate(link.commands, { queryParams: link.queryParams });
    }
  }

  protected remove(): void {
    const id = this.id();
    const subject = this.subject();

    if (id === null) {
      return;
    }

    this.actions.remove(
      {
        id,
        target: subject.target,
        positionMs: subject.positionMs ?? null,
        ofRecording: subject.kind === 'video',
        fileName: subject.fileName,
      },
      () => this.close(),
    );
  }

  private onSaved(bookmark: LibraryBookmark): void {
    const sent = this.sent;

    this.id.set(bookmark.id);
    this.stored.set(sent);
    this.removedElsewhere.set(false);
    this.saved.emit(bookmark);

    // Typed while the answer was awaited: the form stays with it.
    if (this.dirty()) {
      this.keepDraft();

      return;
    }

    this.drafts.remove(this.draftKey());

    if (this.thenNext) {
      this.next.emit();
    } else {
      this.closed.emit();
    }
  }

  private noteRemoval(error: unknown): void {
    if (this.id() !== null && error instanceof ApiError && error.status === 404) {
      this.removedElsewhere.set(true);
      // Save as new makes a new one with what is in the form.
      this.id.set(null);
    }
  }

  private keepDraft(): void {
    if (this.dirty()) {
      this.drafts.keep(this.draftKey(), `The changes to a bookmark in ${this.subject().fileName}`, {
        title: this.title(),
        note: this.note(),
      });
    } else {
      this.drafts.remove(this.draftKey());
    }
  }

  private discard(): void {
    this.drafts.remove(this.draftKey());
    this.title.set(this.stored().title);
    this.note.set(this.stored().note);
  }

  private draftKey(): string {
    const { id, contentId, entryId, positionMs, page } = this.subject();

    return `bookmark:${id ?? `${contentId ?? entryId}:${positionMs ?? page ?? 'whole'}`}`;
  }
}
