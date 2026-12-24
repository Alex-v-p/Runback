import { TestBed } from '@angular/core/testing';
import {
  EnvironmentInjector,
  createEnvironmentInjector,
  runInInjectionContext,
  signal,
} from '@angular/core';
import { Subject, defer, of, throwError } from 'rxjs';

import { REQUEST_NUMBER } from '../../core/api/request-number';
import { ApiError, NO_ANSWER } from '../../core/api/api-error';
import { Messages } from '../../core/messages/messages';
import { ServerStatus } from '../../core/server/server-status';
import { createDialogSave } from './dialog-save';

describe('createDialogSave', () => {
  const isAway = signal(false);
  let answers: Subject<void>[];
  let numbers: (string | null)[];
  let savedCalls: boolean[];

  beforeEach(() => {
    answers = [];
    numbers = [];
    savedCalls = [];
    isAway.set(false);
    TestBed.configureTestingModule({
      providers: [{ provide: ServerStatus, useValue: { isAway } }],
    });
  });

  const save = () =>
    TestBed.runInInjectionContext(() =>
      createDialogSave<void>({
        send: (context) => {
          const answer = new Subject<void>();

          numbers.push(context.get(REQUEST_NUMBER));
          answers.push(answer);

          return answer;
        },
        what: 'The new name',
        detail: () => 'detail',
        label: 'Save',
        saved: (_, changedSince) => savedCalls.push(changedSince),
      }),
    );

  const refused = new ApiError(500, 'internal', 'x', 'x');

  it('reads Try again after a refusal until something is changed', () => {
    const dialog = save();

    dialog.run();
    answers[0].error(refused);

    expect(dialog.label()).toBe('Try again');
    expect(dialog.line()).not.toBe('');

    dialog.changed();

    expect(dialog.label()).toBe('Save');
    expect(dialog.line()).toBe('');
  });

  it('keeps the request number for another try and takes a new one after a change', () => {
    const dialog = save();

    dialog.run();
    answers[0].error(refused);
    dialog.run();
    answers[1].error(refused);
    dialog.changed();
    dialog.run();

    expect(numbers[1]).toBe(numbers[0]);
    expect(numbers[2]).not.toBe(numbers[0]);
  });

  it('keeps its name after "changed on another device", and the next press is new', () => {
    const dialog = save();

    dialog.run();
    answers[0].error(new ApiError(409, 'organisation_changed', 'x', 'x'));

    expect(dialog.label()).toBe('Save');

    dialog.run();

    expect(numbers[1]).not.toBe(numbers[0]);
  });

  it('sends nothing while Runback is away', () => {
    const dialog = save();

    isAway.set(true);
    dialog.run();

    expect(answers).toHaveLength(0);
    expect(dialog.blocked()).not.toBe('');
  });

  it('tells when the form was changed while it was saving', () => {
    const dialog = save();

    dialog.run();
    dialog.changed();
    answers[0].next();
    dialog.run();
    answers[1].next();

    expect(savedCalls).toEqual([true, false]);
  });

  it('keeps its name after a failure of what is no longer in the form', () => {
    const dialog = save();

    dialog.run();
    dialog.changed();
    answers[0].error(refused);

    expect(dialog.line()).not.toBe('');
    expect(dialog.label()).toBe('Save');
  });

  it('takes the red line away for another try, so a second failure is read out', () => {
    const dialog = save();

    dialog.run();
    answers[0].error(refused);
    dialog.run();

    expect(dialog.line()).toBe('');
  });

  it('has no See details while Runback is away, also after an earlier failure', () => {
    const dialog = save();

    dialog.run();
    answers[0].error(refused);
    expect(dialog.withDetails()).toBe(true);

    isAway.set(true);
    expect(dialog.withDetails()).toBe(false);
  });

  const savedAnswerLost = new ApiError(409, 'request_saved', 'x', 'x');

  it('does not send again what was saved, until the form is changed', () => {
    const dialog = save();

    dialog.run();
    answers[0].error(savedAnswerLost);
    dialog.run();

    expect(answers).toHaveLength(1);
    expect(dialog.line()).toContain('was saved');
    expect(dialog.blocked()).not.toBe('');

    dialog.changed();
    dialog.run();

    // Whether what is typed now may follow is for the dialog to say, with `beforeNew`.
    expect(answers).toHaveLength(1);
    expect(dialog.line()).toContain('can’t say');
  });

  it('gives what the earlier try made, and says that the new text is not in it', () => {
    const tries = [throwError(() => new ApiError(0, NO_ANSWER, 'x', 'x')), of('made')];
    const send = vi.fn(() => defer(() => tries.shift()!));
    const saved = vi.fn();
    const dialog = TestBed.runInInjectionContext(() =>
      createDialogSave<string>({
        send,
        what: 'The new name',
        detail: () => 'detail',
        label: 'Save',
        saved,
      }),
    );

    dialog.run();
    dialog.changed();
    dialog.run();

    expect(send).toHaveBeenCalledTimes(1);
    expect(saved.mock.calls).toEqual([['made', true]]);
  });

  it('sends once while the first press still runs', () => {
    const dialog = save();

    dialog.run();
    dialog.run();

    expect(answers).toHaveLength(1);
  });

  it('says in a message when a save fails after the form has gone', () => {
    const form = createEnvironmentInjector([], TestBed.inject(EnvironmentInjector));
    const dialog = runInInjectionContext(form, () =>
      createDialogSave<void>({
        send: () => {
          const answer = new Subject<void>();

          answers.push(answer);

          return answer;
        },
        what: 'The new name',
        detail: () => 'detail',
        label: 'Save',
        saved: () => undefined,
      }),
    );

    dialog.run();
    form.destroy();
    answers[0].error(refused);

    const [message] = TestBed.inject(Messages).messages();

    expect(message.text).toBe('The new name wasn’t saved.');

    TestBed.inject(Messages).press(message.id, 'Try again');

    expect(answers).toHaveLength(2);
  });
});
