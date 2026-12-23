import { HttpContext } from '@angular/common/http';
import { Signal, computed, inject, signal } from '@angular/core';
import { Observable } from 'rxjs';

import { createChange } from '../../core/api/change';
import { ERROR_TEXT } from '../../core/format/errors';
import { ProblemReport } from '../../core/messages/report';
import { SaveFailure, failureOf } from '../../core/messages/save-failure';
import { ServerStatus } from '../../core/server/server-status';

export interface DialogSaveOptions<Result> {
  send: (context: HttpContext) => Observable<Result>;
  /** Starts the sentence when it fails, for example "The new name". */
  what: string;
  /** The whole sentence, where the boards give another one than "… wasn’t saved." */
  failedText?: string;
  /** The sentence of What went wrong. */
  detail: () => string;
  /** The name of the main button, such as "Save". */
  label: string;
  /** First setup, Sign in and Password reset keep the name of their button. */
  keepsName?: boolean;
  /** What it is now on the other device, for "It is … now." */
  isNow?: () => string | null;
  saved: (result: Result) => void;
}

export interface DialogSave {
  readonly busy: Signal<boolean>;
  readonly failure: Signal<SaveFailure | null>;
  /** The words of the red line above the buttons; empty while there is none. */
  readonly line: Signal<string>;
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
  const change = createChange(options.send);

  const busy = signal(false);
  const failure = signal<SaveFailure | null>(null);
  let failedAt = new Date();

  const line = computed(() => {
    if (serverStatus.isAway()) {
      return `${AWAY}. Your text is kept.`;
    }

    const failed = failure();

    if (!failed) {
      return '';
    }

    const now = failed.kind === 'changedElsewhere' ? options.isNow?.() : null;

    return now ? `${failed.text} ${ERROR_TEXT.isNow(now)}` : failed.text;
  });

  return {
    busy: busy.asReadonly(),
    failure: failure.asReadonly(),
    line,
    label: computed(() => {
      const offersRetry = failure()?.canTryAgain && !options.keepsName;

      return offersRetry ? 'Try again' : options.label;
    }),
    blocked: computed(() => (serverStatus.isAway() ? AWAY : '')),
    run: () => {
      if (busy() || serverStatus.isAway()) {
        return;
      }

      busy.set(true);

      change.run().subscribe({
        next: (result) => {
          busy.set(false);
          failure.set(null);
          options.saved(result);
        },
        error: (error: unknown) => {
          const failed = failureOf(error, options.what, options.failedText);

          busy.set(false);
          failedAt = new Date();
          failure.set(failed);

          // The next press is a new change, which goes over what the other device did.
          if (failed.kind === 'changedElsewhere') {
            change.contentsChanged();
          }
        },
      });
    },
    changed: () => {
      change.contentsChanged();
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
