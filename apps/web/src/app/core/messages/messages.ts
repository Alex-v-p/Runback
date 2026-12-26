/** Short messages (rules 162 to 167): that something worked, or failed without blocking. */

import { DestroyRef, Injectable, inject, signal } from '@angular/core';

import { Announcer } from './announcer';
import { ProblemReport } from './report';
import { failureOf } from './save-failure';

/** `note` explains why a greyed button can't be used. */
export type MessageKind = 'worked' | 'failed' | 'note';

export interface MessageAction {
  label: string;
  run: () => void;
  /** An action that is ticked in place and keeps the message, such as Funny. */
  pressed?: boolean;
  /** The message stays, as for See details. */
  keeps?: boolean;
  /** Ctrl Z does this one. */
  isUndo?: boolean;
}

export interface Message {
  id: number;
  kind: MessageKind;
  text: string;
  actions: MessageAction[];
  /** Where the focus goes when the message is used or closed. */
  about?: () => HTMLElement | null;
  /** What failed, such as `sign-out`: a new message about it replaces the earlier one. */
  subject?: string;
  /** Added while messages were to be kept: it stays until it is closed. */
  kept?: boolean;
}

export interface WorkedOptions {
  /** Actions before Undo, at most one beside it. */
  actions?: MessageAction[];
  undo?: () => void;
  about?: () => HTMLElement | null;
}

export interface FailedOptions {
  actions?: MessageAction[];
  retry?: () => void;
  seeDetails?: () => void;
  about?: () => HTMLElement | null;
  /** Names the action and its item. Two items can have the same words, so those don't tell. */
  subject?: string;
}

export interface SaveFailedOptions {
  /** Starts the sentence, for example "Your bookmark at 1:38:22". */
  what: string;
  /** The whole sentence, where the boards give another one than "… wasn’t saved." */
  failed?: string;
  /** The sentence of What went wrong. */
  detail: string;
  retry: () => void;
  /** After "changed on another device": opens the item as it is now, with the owner's text. */
  showIt?: () => void;
  about?: () => HTMLElement | null;
  /** As for `failed`. */
  subject?: string;
}

const WITHOUT_BUTTON_MS = 8_000;

const WITH_BUTTON_MS = 20_000;

const AT_MOST: Readonly<Record<MessageKind, number>> = { worked: 1, failed: 2, note: 1 };

@Injectable({ providedIn: 'root' })
export class Messages {
  private readonly announcer = inject(Announcer);

  private readonly problems = inject(ProblemReport);

  private readonly shown = signal<Message[]>([]);

  private readonly keep = signal(false);

  private readonly timers = new Map<number, ReturnType<typeof setTimeout>>();

  /** Why a message's time stands still: the mouse or the focus is on it. */
  private readonly holds = new Map<number, Set<'mouse' | 'focus'>>();

  private lastId = 0;

  /** The newest first, which stands on top. */
  readonly messages = this.shown.asReadonly();

  /** A setting of the account, set by `AccountSettings`. */
  readonly keepUntilClosed = this.keep.asReadonly();

  constructor() {
    inject(DestroyRef).onDestroy(() => this.timers.forEach(clearTimeout));
  }

  worked(text: string, { actions = [], undo, about }: WorkedOptions = {}): number {
    const all = undo ? [...actions, { label: 'Undo', run: undo, isUndo: true }] : actions;

    this.announcer.say(text);

    return this.add({ kind: 'worked', text, actions: all, about });
  }

  /** Stays until it is closed. */
  failed(
    text: string,
    { actions = [], retry, seeDetails, about, subject }: FailedOptions = {},
  ): number {
    const all = [...actions];

    if (retry) {
      all.push({ label: 'Try again', run: retry });
    }

    if (seeDetails) {
      all.push({ label: 'See details', run: seeDetails, keeps: true });
    }

    this.announcer.alert(text);

    return this.add({ kind: 'failed', text, actions: all, about, subject });
  }

  /** A change that wasn't saved (S-3, S-4, S-19), with the buttons that fit. */
  saveFailed(error: unknown, options: SaveFailedOptions): number {
    const { what, failed, detail, retry, showIt, about, subject } = options;
    const failure = failureOf(error, what, failed);
    const when = new Date();

    if (failure.kind === 'saved') {
      this.announcer.say(failure.text);

      return this.add({ kind: 'worked', text: failure.text, actions: [], about, subject });
    }

    const elsewhere = failure.kind === 'changedElsewhere' && showIt;

    return this.failed(failure.text, {
      actions: elsewhere ? [{ label: 'Show it', run: showIt }] : [],
      retry: failure.canTryAgain ? retry : undefined,
      seeDetails: failure.hasDetails
        ? () => this.problems.show({ sentence: detail, when, reference: failure.reference })
        : undefined,
      about,
      subject,
    });
  }

  /** Something is under way. It stays until the caller closes it. */
  working(text: string): number {
    this.announcer.say(text);

    return this.add({ kind: 'note', text, actions: [], kept: true });
  }

  note(text: string): number {
    this.announcer.say(text);

    return this.add({ kind: 'note', text, actions: [] });
  }

  /** Keeping counts from the next message on; turning it off also lets those on screen go. */
  setKeepUntilClosed(keep: boolean): void {
    this.keep.set(keep);

    if (!keep) {
      this.shown.update((all) => all.map((message) => ({ ...message, kept: false })));
      this.shown().forEach((message) => this.startTime(message));
    }
  }

  press(id: number, label: string): void {
    const message = this.shown().find((each) => each.id === id);
    const action = message?.actions.find((each) => each.label === label);

    if (!message || !action) {
      return;
    }

    if (action.keeps) {
      action.run();

      return;
    }

    if (action.pressed === undefined) {
      this.close(id);
      action.run();

      return;
    }

    action.run();

    const actions = message.actions.map((each) =>
      each === action ? { ...each, pressed: !each.pressed } : each,
    );
    const changed = { ...message, actions };

    this.shown.update((all) => all.map((each) => (each.id === id ? changed : each)));
    this.startTime(changed);
  }

  close(id: number): void {
    this.stopTime(id);
    this.holds.delete(id);
    this.shown.update((all) => all.filter((message) => message.id !== id));
  }

  hold(id: number, by: 'mouse' | 'focus'): void {
    const holds = this.holds.get(id) ?? new Set();

    holds.add(by);
    this.holds.set(id, holds);
    this.stopTime(id);
  }

  /** The time starts again once neither the mouse nor the focus is on it. */
  release(id: number, by: 'mouse' | 'focus'): void {
    this.holds.get(id)?.delete(by);

    const message = this.shown().find((each) => each.id === id);

    if (message) {
      this.startTime(message);
    }
  }

  /** The messages are drawn somewhere else, so nothing says any more that the mouse left them. */
  releaseAll(): void {
    this.holds.clear();
    this.shown().forEach((message) => this.startTime(message));
  }

  /** Ctrl Z: the Undo of the newest message that has one. */
  undoNewest(): boolean {
    for (const message of this.shown()) {
      const undo = message.actions.find((action) => action.isUndo);

      if (undo) {
        this.press(message.id, undo.label);

        return true;
      }
    }

    return false;
  }

  private add(content: Omit<Message, 'id'>): number {
    this.lastId += 1;

    const message = { ...content, id: this.lastId, kept: content.kept || this.keep() };

    // One situation never shows two messages.
    if (message.subject) {
      this.shown()
        .filter((each) => each.subject === message.subject)
        .forEach((each) => this.close(each.id));
    }

    const sameKind = this.shown().filter((each) => each.kind === message.kind);

    // The oldest of its kind makes room; a good one never replaces a failed one.
    sameKind.slice(AT_MOST[message.kind] - 1).forEach((each) => this.close(each.id));

    this.shown.update((all) => [message, ...all]);
    this.startTime(message);

    return message.id;
  }

  private startTime(message: Message): void {
    this.stopTime(message.id);

    if (message.kind === 'failed' || message.kept || this.holds.get(message.id)?.size) {
      return;
    }

    const stays = message.actions.length > 0 ? WITH_BUTTON_MS : WITHOUT_BUTTON_MS;

    this.timers.set(
      message.id,
      setTimeout(() => this.close(message.id), stays),
    );
  }

  private stopTime(id: number): void {
    clearTimeout(this.timers.get(id));
    this.timers.delete(id);
  }
}
