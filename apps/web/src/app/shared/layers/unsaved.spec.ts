import { TestBed } from '@angular/core/testing';

import { UnsavedChanges, UnsavedText } from './unsaved';

describe('UnsavedChanges', () => {
  let unsaved: UnsavedChanges;

  beforeEach(() => (unsaved = TestBed.inject(UnsavedChanges)));

  function changedText(line: string, more: Partial<UnsavedText> = {}) {
    const discard = vi.fn();
    const source = () => ({ line, discard, ...more });

    unsaved.register(source);

    return { source, discard };
  }

  it('asks a part about its own text only', async () => {
    const card = changedText('card');
    const form = changedText('form');
    const answer = unsaved.mayLeave(form.source);

    expect(unsaved.question()?.line).toBe('form');
    unsaved.question()?.answer(true);

    expect(await answer).toBe(true);
    expect(form.discard).toHaveBeenCalled();
    expect(card.discard).not.toHaveBeenCalled();
    expect(await unsaved.mayLeave(() => null)).toBe(true);
  });

  it('asks once about several texts, and keeps or discards them together', async () => {
    const texts = [changedText('card'), changedText('form')];

    const kept = unsaved.mayLeave();

    unsaved.question()?.answer(false);
    expect(await kept).toBe(false);
    texts.forEach(({ discard }) => expect(discard).not.toHaveBeenCalled());

    const left = unsaved.mayLeave();

    expect(['card', 'form']).not.toContain(unsaved.question()?.line);
    unsaved.question()?.answer(true);
    expect(await left).toBe(true);
    texts.forEach(({ discard }) => expect(discard).toHaveBeenCalled());
  });

  it('has the browser warn before a reload only for text that would be lost', () => {
    const isWarned = () => !window.dispatchEvent(new Event('beforeunload', { cancelable: true }));

    changedText('form', { keptOnDevice: true });
    expect(isWarned()).toBe(false);

    changedText('card');
    expect(isWarned()).toBe(true);
  });
});
