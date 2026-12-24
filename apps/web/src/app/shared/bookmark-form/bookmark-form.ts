import { DOCUMENT, NgTemplateOutlet } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  OnInit,
  afterNextRender,
  afterRenderEffect,
  computed,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { Router } from '@angular/router';
import { Observable, catchError, map, of, timeout } from 'rxjs';

import type { Address } from '../../core/addresses/addresses';
import { ApiClient } from '../../core/api/api-client';
import { ApiError, NO_ANSWER } from '../../core/api/api-error';
import { EarlierTry, earlierTryIn } from '../../core/api/change';
import type { components } from '../../core/api/generated/schema';
import { UNREACHABLE_REASON } from '../../core/availability/reasons';
import { Drafts } from '../../core/drafts/drafts';
import { formatClock, formatDate, formatDayAndClock } from '../../core/format/dates';
import { formatPosition } from '../../core/format/durations';
import { returnFocus } from '../../core/keyboard/focus';
import { WindowSize } from '../../core/navigation/window-size';
import { ServerStatus } from '../../core/server/server-status';
import { BookmarkActions } from '../flows/bookmark-actions';
import { placeWords } from '../flows/place-words';
import { Dialog } from '../layers/dialog';
import { createDialogSave } from '../layers/dialog-save';
import type { MenuItem } from '../layers/menus';
import { MenuFor } from '../layers/menu-for';
import { SaveFailedLine } from '../layers/save-failed-line';
import { UnsavedChanges, UnsavedSource } from '../layers/unsaved';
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

type BookmarkPage = components['schemas']['Page_LibraryBookmark_'];

interface Text {
  title: string;
  note: string;
}

const UNSAVED_LINE = 'The changes to this bookmark are not saved.';

const REMOVED_ELSEWHERE = 'This bookmark was removed on another device.';

const AWAY_TEXT = 'Runback can’t be reached. What you typed stays here.';

const LOOK_TIMEOUT_MS = 10_000;

// The newest come first, so a bookmark that was just made is among them.
const LOOK_AT_MOST = 200;

const NOTE_LINES = 3;

const NOTE_LINES_AT_MOST = 6;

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

  /** Where the cursor is when the form opens: "Add a note" starts in the note. */
  readonly startAt = input<'name' | 'note'>('name');

  /** "Play from here" or "Open", which leads to the file. */
  readonly link = input<Address | null>(null);

  /**
   * Where the focus goes when the form beside the video closes. Needed when the form stands in the
   * place of the button that opened it: that button is gone by then, and a new one is there.
   */
  readonly focusAfter = input<(() => HTMLElement | null | undefined) | null>(null);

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

  private readonly document = inject(DOCUMENT);

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  private readonly dialog = viewChild(Dialog);

  private readonly nameField = viewChild('nameField', { read: ElementRef });

  private readonly noteField = viewChild('noteField', { read: ElementRef });

  protected readonly title = signal('');

  protected readonly note = signal('');

  /** What the server has. */
  private readonly stored = signal<Text>({ title: '', note: '' });

  /** Null until it exists, and again once it was removed elsewhere. */
  private readonly id = signal<string | null>(null);

  protected readonly removedElsewhere = signal(false);

  /** A save that failed after the removal was found out. */
  private readonly failedSinceRemoval = signal(false);

  /** Another bookmark has the place a new one was asked for. */
  private readonly taken = signal(false);

  /** When the text that came back from this device was typed. */
  private readonly keptAt = signal<number | null>(null);

  private destroyed = false;

  /** The owner chose Leave, so what was typed isn't kept any more, also not by a late answer. */
  private left = false;

  /** False when the device couldn't keep what was typed. */
  private onDevice = true;

  private thenNext = false;

  private sent: Text = { title: '', note: '' };

  /** What was sent and is or may be saved: then `stored` may be older than what the server has. */
  private readonly unsettled = signal<Text | null>(null);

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
    () => this.tooLong() || (this.exists() && !this.dirty() && this.unsettled() === null),
  );

  protected readonly removing = computed(() => {
    const id = this.id();

    return id !== null && this.actions.isRemoving(id);
  });

  /** A save that can't work now. */
  protected readonly saveOff = computed(
    () => this.nothingToSave() || this.removing() || this.taken(),
  );

  protected readonly save = createDialogSave<BookmarkChange>({
    send: (context) => {
      const id = this.id();
      const text = { title: this.title(), note: this.note() };

      this.sent = text;
      this.taken.set(false);

      return id === null
        ? this.api.post<BookmarkChange>(
            '/library/bookmarks',
            newBookmarkBody(this.subject(), text.title, text.note),
            context,
          )
        : this.api.patch<BookmarkChange>(
            `/library/bookmarks/${id}`,
            this.changedFields(text),
            context,
          );
    },
    beforeNew: (earlier) => this.settleEarlier(earlier),
    failed: (error) => this.noteFailure(error),
    what: 'Your bookmark',
    detail: () => 'Runback couldn’t save this bookmark.',
    label: 'Save',
    awayText: AWAY_TEXT,
    saved: ({ bookmark }) => this.onSaved(bookmark),
    savedWithoutAnswer: () => this.onSavedWithoutAnswer(),
  });

  protected readonly unreachable = computed(() =>
    this.serverStatus.isAway() ? UNREACHABLE_REASON : '',
  );

  private readonly showsRemoval = computed(
    () =>
      this.removedElsewhere() &&
      !this.serverStatus.isAway() &&
      !(this.failedSinceRemoval() && this.save.failure()),
  );

  private readonly showsTaken = computed(() => this.taken() && !this.serverStatus.isAway());

  protected readonly line = computed(() => {
    if (this.showsTaken()) {
      return `There is already a bookmark ${placeWords(this.subject())}.`;
    }

    return this.showsRemoval() ? REMOVED_ELSEWHERE : this.save.line();
  });

  protected readonly withDetails = computed(
    () => !this.showsTaken() && !this.showsRemoval() && this.save.withDetails(),
  );

  protected readonly mainLabel = computed(() => {
    if (this.taken()) {
      return 'Save';
    }

    return this.showsRemoval() ? 'Save as new' : this.save.label();
  });

  protected readonly keptLine = computed(() => {
    const typedAt = this.keptAt();

    if (typedAt === null || !this.dirty() || this.line()) {
      return '';
    }

    const when = new Date(typedAt);
    const today = formatDate(when) === formatDate(new Date());
    const since = today ? formatClock(when) : formatDayAndClock(when, new Date());

    return `Not saved yet. Kept on this device since ${since}.`;
  });

  /** The text of this form alone, for closing it. */
  private readonly unsavedText: UnsavedSource = () =>
    this.dirty()
      ? { line: UNSAVED_LINE, discard: () => this.discard(), keptOnDevice: this.onDevice }
      : null;

  constructor() {
    const stop = this.unsavedChanges.register(this.unsavedText);

    const opener = this.document.activeElement;

    // After the dialog, which puts the cursor in the first field, has done so.
    afterNextRender(() => queueMicrotask(() => this.focusStart()));

    // Six lines at most, then it scrolls.
    afterRenderEffect(() => {
      this.note();
      this.fitNote();
    });

    inject(DestroyRef).onDestroy(() => {
      this.destroyed = true;
      stop();

      // A dialog gives the focus back itself.
      if (this.inline()) {
        queueMicrotask(() => this.giveFocusBack(this.focusAfter()?.() ?? opener));
      }
    });
  }

  ngOnInit(): void {
    const { id, title, note } = this.subject();
    const stored = { title: title ?? '', note: note ?? '' };

    this.id.set(id);

    const draft = this.drafts.read(this.draftKey());

    // A field the owner hadn't changed takes what is stored now.
    const restored = (field: keyof Text, from: string) => {
      const kept = draft?.fields[field];

      return kept === undefined || kept === draft?.fields[from] ? stored[field] : kept;
    };

    this.stored.set(stored);
    this.title.set(restored('title', 'fromTitle'));
    this.note.set(restored('note', 'fromNote'));

    if (draft) {
      this.keptAt.set(this.dirty() ? draft.typedAt : null);

      if (!this.dirty()) {
        this.drafts.remove(this.draftKey());
      }
    }
  }

  protected typed(field: 'title' | 'note', value: string): void {
    (field === 'title' ? this.title : this.note).set(value);
    this.save.changed();
    this.taken.set(false);
    this.left = false;
    this.keepDraft();
  }

  protected press(thenNext = false): void {
    if (this.save.busy() || this.removing() || this.taken()) {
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
    } else if (!this.save.busy() && (await this.unsavedChanges.mayLeave(this.unsavedText))) {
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

    // Nobody knows yet whether the text is saved.
    if (this.save.busy()) {
      return;
    }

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
        page: subject.page,
        ofRecording: subject.kind === 'video',
        fileName: subject.fileName,
      },
      {
        // Try again in the message can finish after the form is gone.
        removed: () => (this.destroyed ? this.drafts.remove(this.draftKey()) : this.close()),
      },
    );
  }

  /** A field the owner didn't change is left out, so another device's text stays. */
  private changedFields(text: Text): Partial<Record<keyof Text, string | null>> {
    const stored = this.stored();
    const unsettled = this.unsettled();
    const isChanged = (field: keyof Text) =>
      text[field] !== stored[field] ||
      (unsettled !== null && unsettled[field] !== stored[field]);

    return {
      ...(isChanged('title') && { title: text.title || null }),
      ...(isChanged('note') && { note: text.note || null }),
    };
  }

  /**
   * The owner typed on after a lost answer. When that try made the bookmark, the new text becomes a
   * change of it; it is never made a second time.
   */
  private settleEarlier(earlier: EarlierTry<BookmarkChange>): Observable<boolean> {
    if (earlier.kind === 'saved') {
      this.takeAsSaved(earlier.result.bookmark.id);

      // Typed back to what was sent: there is nothing more to save.
      return of(this.dirty());
    }

    const id = this.id();

    if (id !== null) {
      if (earlier.kind === 'savedWithoutAnswer') {
        this.takeAsSaved(id);

        return of(this.dirty());
      }

      return of(true);
    }

    return this.findMade().pipe(
      map((made) => {
        // Another device's bookmark isn't taken over: the server refuses a second one there.
        const isOurs =
          made !== undefined &&
          (earlier.kind === 'savedWithoutAnswer' ||
            ((made.title ?? '') === this.sent.title && (made.note ?? '') === this.sent.note));

        if (isOurs) {
          this.takeAsSaved(made.id);
        }

        return !isOurs || this.dirty();
      }),
      // Not known either way, so nothing is sent; the next press looks again.
      catchError(() => of(false)),
    );
  }

  /** The bookmark on the place this form is about. */
  private findMade(): Observable<LibraryBookmark | undefined> {
    const { target, contentId, entryId, positionMs, page } = this.subject();
    const isMoment = target === 'moment';

    return this.api
      .get<BookmarkPage>('/library/bookmarks', {
        target,
        // For a second this only adds its position in this version.
        content_id: isMoment ? contentId : null,
        entry_id: isMoment ? null : entryId,
        limit: LOOK_AT_MOST,
      })
      .pipe(
        timeout(LOOK_TIMEOUT_MS),
        map(({ items }) =>
          items.find((each) => {
            if (!isMoment) {
              return each.page_number === (page ?? null);
            }

            const isInThisVersion = each.content_id === contentId;

            return (isInThisVersion ? each.position_ms : each.shown_position_ms) === positionMs;
          }),
        ),
      );
  }

  /** What was sent is what the server has. */
  private takeAsSaved(id: string): void {
    const sentUnder = this.draftKey();
    const keptByAnother = this.isKeptByAnother();

    this.id.set(id);
    this.stored.set(this.sent);
    this.unsettled.set(null);
    this.removedElsewhere.set(false);
    this.keptAt.set(null);

    if (this.left) {
      this.title.set(this.sent.title);
      this.note.set(this.sent.note);
    }

    if (!keptByAnother) {
      // A new bookmark has its own key from now on.
      if (sentUnder !== this.draftKey()) {
        this.drafts.remove(sentUnder);
      }

      this.keepDraft();
    }
  }

  /** The form was opened again before the answer to this one came, and typed in. */
  private isKeptByAnother(): boolean {
    const kept = this.drafts.read(this.draftKey())?.fields;

    return (
      this.destroyed &&
      kept !== undefined &&
      (kept['title'] !== this.title() || kept['note'] !== this.note())
    );
  }

  private onSaved(bookmark: LibraryBookmark): void {
    this.takeAsSaved(bookmark.id);

    if (this.destroyed) {
      return;
    }

    this.saved.emit(bookmark);

    // Typed while the answer was awaited: the form stays with it.
    if (this.dirty()) {
      return;
    }

    if (this.thenNext) {
      this.next.emit();
    } else {
      this.closed.emit();
    }
  }

  /** Saved, but the server's copy didn't come: the page looks again and shows it. */
  private onSavedWithoutAnswer(): void {
    const isAsSent = this.title() === this.sent.title && this.note() === this.sent.note;

    // What was typed since stays, on the device and in the form.
    if (!isAsSent && !this.left) {
      return;
    }

    if (!this.isKeptByAnother()) {
      this.drafts.remove(this.draftKey());
    }

    this.stored.set(this.sent);
    this.unsettled.set(null);
    this.keptAt.set(null);

    if (!this.destroyed) {
      this.closed.emit();
    }
  }

  private noteFailure(error: unknown): void {
    if (this.removedElsewhere()) {
      this.failedSinceRemoval.set(true);
    }

    if (!(error instanceof ApiError)) {
      return;
    }

    const isOrMayBeSaved =
      error.code === NO_ANSWER || error.afterNoAnswer || earlierTryIn(error) !== null;

    this.unsettled.set(isOrMayBeSaved ? this.sent : null);

    if (this.id() !== null && error.status === 404) {
      this.removedElsewhere.set(true);
      // Save as new makes a new one with what is in the form.
      this.id.set(null);
    }

    this.taken.set(error.status === 409 && error.code === 'already_bookmarked');
  }

  private keepDraft(): void {
    if (this.dirty()) {
      const subject = `The changes to a bookmark in ${this.subject().fileName}`;

      this.onDevice = this.drafts.keep(this.draftKey(), subject, {
        title: this.title(),
        note: this.note(),
        // What the typing started from, to tell which fields the owner changed.
        fromTitle: this.stored().title,
        fromNote: this.stored().note,
      });
    } else {
      this.drafts.remove(this.draftKey());
    }
  }

  private discard(): void {
    this.left = true;
    this.drafts.remove(this.draftKey());
    this.title.set(this.stored().title);
    this.note.set(this.stored().note);
  }

  private focusStart(): void {
    // A dialog has put the cursor in the name already.
    if (this.destroyed || (!this.inline() && this.startAt() === 'name')) {
      return;
    }

    const field = this.startAt() === 'note' ? this.noteField() : this.nameField();

    field?.nativeElement.querySelector('input, textarea')?.focus();
  }

  /** Not when the owner, or the form that takes this one's place, has the focus by now. */
  private giveFocusBack(opener: Element | null): void {
    const active = this.document.activeElement;

    if (active === null || active === this.document.body || this.host.contains(active)) {
      returnFocus(opener, this.document);
    }
  }

  private fitNote(): void {
    const area: HTMLTextAreaElement | null | undefined =
      this.noteField()?.nativeElement.querySelector('textarea');

    if (!area) {
      return;
    }

    area.rows = NOTE_LINES;

    while (area.rows < NOTE_LINES_AT_MOST && area.scrollHeight > area.clientHeight) {
      area.rows += 1;
    }
  }

  private draftKey(): string {
    const { id: openedId, contentId, entryId, positionMs, page } = this.subject();
    // One that was removed elsewhere keeps its key until it is saved as new.
    const id = this.id() ?? openedId;

    return `bookmark:${id ?? `${contentId ?? entryId}:${positionMs ?? page ?? 'whole'}`}`;
  }
}
