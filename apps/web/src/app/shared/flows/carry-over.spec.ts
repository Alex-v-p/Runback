import { CarryOverFacts, carriedFacts, carriedMessage, carryOverRows } from './carry-over';

const facts: CarryOverFacts = {
  kind: 'video',
  bookmarks: { carried: 4, of: 4 },
  notes: 1,
  placeMs: 4_360_000,
  recorded: {
    date: { local: '2024-03-14T00:00:00', precision: 'day', origin: 'owner' },
    confirmed: false,
  },
  linkedFiles: 2,
};

describe('carry over', () => {
  it('has a line only for what exists, in the order of the dialog', () => {
    expect(carryOverRows(facts).map((row) => `${row.label}: ${row.value}`)).toEqual([
      'Bookmarks: 4',
      'Your note about the recording: 1',
      'Your place: 1:12:40',
      'Recorded: 14 March 2024, set by you',
      'Linked files: 2',
    ]);
    expect(carryOverRows({ kind: 'pdf', notes: 1, bookmarks: { carried: 2, of: 3 } })).toEqual([
      { label: 'Bookmarks', value: '2 of 3' },
      { label: 'Your note', value: '1' },
    ]);
  });

  it('names everything that came along', () => {
    expect(carriedMessage(facts)).toBe(
      'Carried over 4 bookmarks, 1 note, your place, the date and 2 linked files',
    );
    expect(carriedMessage({ kind: 'image', savedToBookmarks: true })).toBe(
      'Carried over your bookmark on the whole file',
    );
  });

  it('counts what the answer says came along', () => {
    const came = carriedFacts(facts, {
      bookmarks: 3,
      notes: 0,
      position: false,
      left_behind: [],
      event_id: 'e1',
    });

    expect(carriedMessage(came)).toBe('Carried over 3 bookmarks, the date and 2 linked files');
  });
});
