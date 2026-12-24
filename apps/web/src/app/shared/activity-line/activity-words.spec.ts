import { historyLine } from './activity-line.testing';
import { dayHeading, highlight, resultLabel } from './activity-words';

const now = new Date('2026-12-23T12:00:00Z');

describe('the words of a history line', () => {
  it('adds the year to a day of another year', () => {
    expect(dayHeading('2025-11-30T12:00:00Z', now)).toBe('Sunday 30 November 2025');
    expect(dayHeading('2026-12-21T12:00:00Z', now)).toBe('Monday 21 December');
  });

  it('gives each result its own label and a saved change none', () => {
    const label = (changed: Parameters<typeof historyLine>[0]) =>
      resultLabel(historyLine(changed), now)?.words ?? null;
    const link = { id: 'later', occurred_at: '2026-12-23T14:44:00Z' };

    expect(label({})).toBeNull();
    expect(label({ outcome: 'failed' })).toBe('Failed');
    expect(label({ has_failed_parts: true })).toBe('Partly done');
    expect(label({ outcome: 'cancelled' })).toBe('Cancelled');
    expect(label({ outcome: 'rejected' })).toBe('You said no');
    expect(label({ outcome: 'rejected', actor_type: 'app' })).toBeNull();
    expect(label({ outcome: 'pending', action: 'media.preview_requested' })).toBe('Still busy');
    expect(label({ outcome: 'pending', action: 'dataset.unavailable' })).toBe('Not solved yet');
    expect(label({ outcome: 'pending', action: 'scan.needs_confirmation' })).toBe(
      'Waiting for you',
    );
    expect(label({ outcome: 'pending', answered_by: link })).toBeNull();
    expect(label({ undone_by: link, corrected_by_ids: ['later'] })).toBe('Undone at 15:44');
    expect(label({ corrected_by_ids: ['later'] })).toBe('Corrected later');
  });

  it('marks the searched words without minding capitals and accents', () => {
    const found = (text: string, words: string[]) =>
      highlight(text, words)
        .filter((piece) => piece.found)
        .map((piece) => piece.text);

    expect(found('Red Wárden, first try', ['warden'])).toEqual(['Wárden']);
    // Two letters fit only the start of a word.
    expect(found('Added a bed', ['ed'])).toEqual([]);
  });
});
