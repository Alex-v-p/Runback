import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { Subject } from 'rxjs';

import { REQUEST_NUMBER } from '../../core/api/request-number';
import { ApiError } from '../../core/api/api-error';
import { ServerStatus } from '../../core/server/server-status';
import { createDialogSave } from './dialog-save';

describe('createDialogSave', () => {
  const isAway = signal(false);
  let answers: Subject<void>[];
  let numbers: (string | null)[];

  beforeEach(() => {
    answers = [];
    numbers = [];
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
        saved: () => undefined,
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
});
