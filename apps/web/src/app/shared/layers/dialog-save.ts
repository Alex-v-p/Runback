import { HttpContext } from '@angular/common/http';
import { DestroyRef, Signal, computed, inject, signal } from '@angular/core';
import { Observable } from 'rxjs';

import { ApiError } from '../../core/api/api-error';
import { BeforeNew, createChange } from '../../core/api/change';
import { UNKNOWN_CODE } from '../../core/api/request-number';
import { ERROR_TEXT } from '../../core/format/errors';
import { Messages } from '../../core/messages/messages';
import { ProblemReport } from '../../core/messages/report';
import { SaveFailure, failureOf } from '../../core/messages/save-failure';
import { ServerStatus } from '../../core/server/server-status';

export interface DialogSaveOptions<Result> {
  send: (context: HttpContext) => Observable<Result>;
  /**
   * The owner typed on after a lost answer, and that try is or may be saved (see `EarlierTry`).
   * `REPEATABLE` for a dialog that sets something, such as a name. Without it, as for one that
   * makes something new, `saved` gets what the earlier try made, with `changedSince` true.
   */
  beforeNew?: BeforeNew<Result>;
  /** Starts the sentence when it fails, for example "The new name". */
  what: string;
  /** The whole sentence, where the boards give another one than "… wasn’t saved." */
  failedText?: string;
  /** The sentence of What went wrong. */
  detail: () => string;
  /** The name of the main button, such as "Save". */
  label: string;
  /** The whole sentence while Runback can't be reached, where the boards give another one. */
  awayText?: string;
  /** First setup, Sign in and Password reset keep the name of their button. */
  keepsName?: boolean;
  /** What it is now on the other device, for "It is … now." */
  isNow?: () => string | null;
  /** `changedSince`: the form was changed after that was sent, so it still holds unsaved text. */
  saved: (result: Result, changedSince: boolean) => void;
  /**
   * It was saved, but its answer is lost: a message says so, and this closes what is open. Without
   * it the line says so and the main button is greyed until the form is changed.
   */
  savedWithoutAnswer?: (changedSince: boolean) => void;
  /** Every failure of a press, before its line is shown. */
  failed?: (error: unknown) => void;
}

export interface DialogSave {
  readonly busy: Signal<boolean>;
  readonly failure: Signal<SaveFailure | null>;
  /** The words of the red line above the buttons; empty while there is none. */
  readonly line: Signal<string>;
  /** Whether See details stands beside that line. */
  readonly withDetails: Signal<boolean>;
  readonly label: Signal<string>;
  /** Why the main button is greyed; empty when it can be used. */
  readonly blocked: Signal<string>;
  run(): void;
  /** Call for every change in the form. */
  changed(): void;
  seeDetails(): void;
}

const AWAY = 'Runback can’t be reached';

/** The saving of a dialog, sheet or form (rule 379). Call in an injection context. */
export function createDialogSave<Result>(options: DialogSaveOptions<Result>): DialogSave {
  const serverStatus = inject(ServerStatus);
  const problems = inject(ProblemReport);
  const messages = inject(Messages);
  /** What is in the form was not sent: changed since, or held back for an earlier try. */
  let unsent = false;

  const change = createChange<Result>((context) => {
    unsent = false;

    return options.send(context);
  }, options.beforeNew);

  const busy = signal(false);
  const failure = signal<SaveFailure | null>(null);
  /** The form was changed since the last press, which the answer to it doesn't know. */
  const changedSince = signal(false);
  let failedAt = new Date();
  /** The form is gone, so a failure has no line to stand in. */
  let left = false;

  inject(DestroyRef).onDestroy(() => (left = true));

  const line = computed(() => {
    if (serverStatus.isAway()) {
      return options.awayText ?? `${AWAY}. Your text is kept.`;
    }

    const failed = failure();

    if (!failed) {
      return '';
    }

    const now = failed.kind === 'changedElsewhere' ? options.isNow?.() : null;

    return now ? `${failed.text} ${ERROR_TEXT.isNow(now)}` : failed.text;
  });

  const run = () => {
    if (busy() || serverStatus.isAway()) {
      return;
    }

    busy.set(true);
    changedSince.set(false);
    // A second failure is only read out when its line is new.
    failure.set(null);

    change.run().subscribe({
      next: (result) => {
        busy.set(false);
        options.saved(result, unsent);
      },
      error: (error: unknown) => {
        busy.set(false);
        options.failed?.(error);
        failed(error);
      },
    });
  };

  function failed(error: unknown): void {
    let found = failureOf(error, options.what, options.failedText);

    if (found.kind === 'saved' && options.savedWithoutAnswer) {
      messages.note(found.text);
      options.savedWithoutAnswer(unsent);

      return;
    }

    // "This was saved" would be untrue about what the form says now.
    if (found.kind === 'saved' && unsent) {
      found = failureOf(new ApiError(409, UNKNOWN_CODE, '', ''), options.what);
    }

    if (left) {
      messages.saveFailed(error, {
        what: options.what,
        failed: options.failedText,
        detail: options.detail(),
        retry: run,
      });

      return;
    }

    failedAt = new Date();
    failure.set(found);

    // The next press is a new change, which goes over what the other device did.
    if (found.kind === 'changedElsewhere') {
      change.contentsChanged();
    }
  }

  return {
    busy: busy.asReadonly(),
    failure: failure.asReadonly(),
    line,
    withDetails: computed(() => !serverStatus.isAway() && !!failure()?.hasDetails),
    label: computed(() => {
      const offersRetry = failure()?.canTryAgain && !changedSince() && !options.keepsName;

      return offersRetry ? 'Try again' : options.label;
    }),
    blocked: computed(() => {
      if (serverStatus.isAway()) {
        return AWAY;
      }

      // Pressing again would save it a second time.
      return failure()?.kind === 'saved' ? ERROR_TEXT.savedWithoutAnswer : '';
    }),
    run: () => {
      if (failure()?.kind !== 'saved') {
        run();
      }
    },
    changed: () => {
      change.contentsChanged();
      unsent = true;
      changedSince.set(true);
      failure.set(null);
    },
    seeDetails: () =>
      problems.show({
        sentence: options.detail(),
        when: failedAt,
        reference: failure()?.reference ?? null,
      }),
  };
}
