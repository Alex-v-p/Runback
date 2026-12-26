import { DestroyRef, Injectable, effect, inject, signal, untracked } from '@angular/core';
import { Subscription } from 'rxjs';

import { ApiClient } from '../api/api-client';
import { ApiError, NO_ANSWER } from '../api/api-error';
import { Change, REPEATABLE, createChange } from '../api/change';
import type { components } from '../api/generated/schema';
import { QUIET_CHANGE, SAVED_CODE } from '../api/request-number';
import { Shortcuts } from '../keyboard/shortcuts';
import { Messages } from '../messages/messages';
import { SharedLook } from '../refresh/shared-look';
import { SessionState } from '../session/session-state';
import { Theme } from '../theme/theme';

export type Preferences = components['schemas']['Preferences'];

/** Only the settings that are changed. */
export type PreferenceChange = Partial<Preferences>;

type Name = keyof Preferences;

/** One request, with everything that waits for it. */
interface Batch {
  body: PreferenceChange;
  change: Change<Preferences>;
  /** When each setting in it was chosen, to tell whether a newer choice came since. */
  chosenAt: Partial<Record<Name, number>>;
  waiting: ((saved: boolean) => void)[];
  /** It was sent before, so the answer may be the one that was kept then. */
  isRepeat: boolean;
}

/**
 * The settings that belong to the account and hold on every device. A choice shows at once; one
 * request is on its way at a time, so that an older choice doesn't land on top of a newer one. Only
 * a request without an answer can still do so, when Runback works on it for more than 10 seconds:
 * the next look then shows what holds. A choice that wasn't saved goes back, with a message.
 */
@Injectable({ providedIn: 'root' })
export class AccountSettings {
  private readonly api = inject(ApiClient);

  private readonly session = inject(SessionState);

  private readonly messages = inject(Messages);

  private readonly shortcuts = inject(Shortcuts);

  private readonly theme = inject(Theme);

  /** What the server last said; until then what this device does anyway. */
  private confirmed: Preferences = {
    theme: this.theme.choice(),
    single_keys: this.shortcuts.singleKeys(),
    keep_messages: this.messages.keepUntilClosed(),
    viewer_details: true,
    viewer_outline: false,
    pdf_page_list: true,
    pdf_fit: 'width',
  };

  private readonly shown = signal<Preferences>(this.confirmed);

  /** The settings as they show, a choice on its way included. */
  readonly values = this.shown.asReadonly();

  private sending: Batch | null = null;

  private queued: Batch | null = null;

  private readonly lastChosen: Partial<Record<Name, number>> = {};

  private choices = 0;

  /** Goes up when a save starts or ends: what was asked for before may be older than it. */
  private revision = 0;

  private loading: Subscription | null = null;

  /** The messages about choices that weren't saved, by their number. */
  private readonly failures = new Map<number, Name[]>();

  constructor() {
    const stopLooking = inject(SharedLook).register(() => this.load());

    inject(DestroyRef).onDestroy(() => {
      stopLooking();
      this.loading?.unsubscribe();
    });

    let wasSignedOut = false;

    effect(() => {
      const signedOut = this.session.signedOut();

      if (wasSignedOut && !signedOut) {
        untracked(() => this.load());
      }

      wasSignedOut = signedOut;
    });

    effect(() => {
      if (this.session.endedByOwner()) {
        untracked(() => this.drop());
      }
    });

    untracked(() => this.load());
  }

  /** True once the server has it; false when it wasn't saved, which a message has said. */
  change(body: PreferenceChange): Promise<boolean> {
    const names = Object.keys(body) as Name[];

    this.choices += 1;
    names.forEach((name) => (this.lastChosen[name] = this.choices));
    this.closeSuperseded();

    return new Promise((resolve) => {
      const chosenAt = Object.fromEntries(names.map((name) => [name, this.choices]));

      this.enqueue({ body, chosenAt, waiting: [resolve] });
    });
  }

  private enqueue(next: Omit<Batch, 'change' | 'isRepeat'>): void {
    const earlier = this.queued;
    const body = { ...earlier?.body, ...next.body };

    this.queued = this.batch(body, { ...earlier?.chosenAt, ...next.chosenAt }, [
      ...(earlier?.waiting ?? []),
      ...next.waiting,
    ]);
    this.apply();
    this.pump();
  }

  private batch(
    body: PreferenceChange,
    chosenAt: Batch['chosenAt'],
    waiting: Batch['waiting'],
  ): Batch {
    const change = createChange<Preferences>(
      (context) =>
        // No other part shows these settings, so nothing else needs a new look.
        this.api.put<Preferences>('/preferences', body, context.set(QUIET_CHANGE, true)),
      REPEATABLE,
    );

    return { body, change, chosenAt, waiting, isRepeat: false };
  }

  private pump(): void {
    if (this.sending || !this.queued) {
      return;
    }

    this.send(this.queued);
  }

  private send(batch: Batch): void {
    this.queued = null;
    this.sending = batch;
    this.revision += 1;

    const { isRepeat } = batch;

    batch.isRepeat = true;

    batch.change.run().subscribe({
      next: (stored) => {
        if (this.sending !== batch) {
          return;
        }

        // A kept answer holds every setting as it was then; only the chosen ones are sure.
        this.confirmed = isRepeat ? { ...this.confirmed, ...batch.body } : stored;
        this.finished(batch, true);

        if (isRepeat) {
          this.load();
        }
      },
      error: (error: unknown) => {
        if (this.sending === batch) {
          this.failed(batch, error);
        }
      },
    });
  }

  private finished(batch: Batch, saved: boolean): void {
    this.sending = null;
    this.revision += 1;
    batch.waiting.forEach((resolve) => resolve(saved));
    this.apply();
    this.pump();
  }

  private failed(batch: Batch, error: unknown): void {
    const isSaved = error instanceof ApiError && error.code === SAVED_CODE;
    let retry = batch;

    // Without a session nothing more is sent by itself; Try again holds all of it.
    if (error instanceof ApiError && error.status === 401 && this.queued) {
      const { queued } = this;

      this.queued = null;
      retry = this.batch(
        { ...batch.body, ...queued.body },
        { ...batch.chosenAt, ...queued.chosenAt },
        [],
      );
      queued.waiting.forEach((resolve) => resolve(false));
    }

    this.report(retry, error);

    if (isSaved) {
      this.confirmed = { ...this.confirmed, ...batch.body };
    }

    this.finished(batch, isSaved);

    // It may be saved after all, or another device chose something: show what is there.
    this.load();
  }

  private report(batch: Batch, error: unknown): void {
    const names = Object.keys(batch.body) as Name[];
    const replaced = names.every((name) => this.lastChosen[name] !== batch.chosenAt[name]);

    // A newer choice is on its way: how the older one ended no longer matters.
    if (replaced) {
      return;
    }

    const id = this.messages.saveFailed(error, {
      what: 'Your choice',
      failed: names.join() === 'theme' ? 'Your colours weren’t saved.' : undefined,
      detail: 'Runback couldn’t save this setting.',
      retry: () => this.retry(batch),
      subject: `setting ${names.join(' ')}`,
    });

    this.failures.set(id, names);
  }

  /** Try again: the very same request, unless a newer choice has replaced a part of it. */
  private retry(batch: Batch): void {
    const names = Object.keys(batch.body) as Name[];
    const still = names.filter((name) => this.lastChosen[name] === batch.chosenAt[name]);

    if (still.length === names.length && !this.sending && !this.queued) {
      this.send(batch);
      this.apply();
    } else if (still.length > 0) {
      const body = Object.fromEntries(still.map((name) => [name, batch.body[name]]));

      this.enqueue({ body, chosenAt: batch.chosenAt, waiting: [] });
    }
  }

  /** A message about a setting that has been chosen anew has nothing left to say. */
  private closeSuperseded(): void {
    for (const [id, names] of this.failures) {
      if (names.every((name) => this.lastChosen[name] === this.choices)) {
        this.messages.close(id);
        this.failures.delete(id);
      }
    }
  }

  private load(): void {
    this.loading?.unsubscribe();

    const revision = this.revision;

    this.loading = this.api.get<Preferences>('/preferences').subscribe({
      next: (stored) => {
        if (revision === this.revision && !this.sending) {
          this.confirmed = stored;
          this.apply();
        }
      },
      // The next look asks again; until then what shows stays.
      error: () => undefined,
    });
  }

  /** Signed out by hand: what waits is not sent any more. */
  private drop(): void {
    const waiting = [...(this.sending?.waiting ?? []), ...(this.queued?.waiting ?? [])];

    this.sending = null;
    this.queued = null;
    this.revision += 1;
    this.failures.clear();
    this.loading?.unsubscribe();
    waiting.forEach((resolve) => resolve(false));
  }

  private apply(): void {
    const next = { ...this.confirmed, ...this.sending?.body, ...this.queued?.body };

    this.shown.set(next);

    untracked(() => {
      if (next.theme !== this.theme.choice()) {
        this.theme.choose(next.theme);
      }

      if (next.single_keys !== this.shortcuts.singleKeys()) {
        this.shortcuts.setSingleKeys(next.single_keys);
      }

      // Setting it again would start the time of every message on screen anew.
      if (next.keep_messages !== this.messages.keepUntilClosed()) {
        this.messages.setKeepUntilClosed(next.keep_messages);
      }
    });
  }
}
