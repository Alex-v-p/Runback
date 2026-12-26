import type { SelectableItem } from './selection';
import { selectionActions, selectionCount, selectionLines } from './selection-actions';

const video: SelectableItem = { id: 'v', kind: 'video', gameId: 'terraria' };

const pdf: SelectableItem = { id: 'p', kind: 'pdf' };

const ids = (items: SelectableItem[]) =>
  selectionActions(items, { unreachable: false }).map((action) => action.id);

describe('selection actions', () => {
  it('offers what fits every ticked item', () => {
    expect(ids([video, video])).toEqual(['saveToBookmarks', 'fixGame', 'addToPlaythrough', 'hide']);
    expect(ids([pdf])).toEqual(['saveToBookmarks', 'fixGame', 'linkToRecording', 'hide']);
    expect(ids([video, pdf])).toEqual(['saveToBookmarks', 'fixGame', 'hide']);
    expect(ids([])).toEqual([]);
  });

  it('turns round when all are bookmarked or hidden', () => {
    expect(ids([{ ...pdf, bookmarked: true, hidden: true }])).toEqual([
      'removeFromBookmarks',
      'fixGame',
      'linkToRecording',
      'showAgain',
    ]);
  });

  it('counts by kind when there are several', () => {
    expect(selectionCount([video, video])).toBe('2 selected');
    expect(selectionCount([video, video, pdf])).toBe('2 videos and 1 PDF');
  });

  it('shows the first two lines that fit', () => {
    const items = [{ ...video, away: true }, pdf];

    expect(selectionLines(items, { unreachable: false })).toHaveLength(2);
    expect(selectionLines(items, { unreachable: true, tooMany: true })).toEqual([
      'Runback can’t be reached',
      '500 is the most at once.',
    ]);
    expect(selectionLines([video, { ...video, gameId: 'other' }], { unreachable: false })).toEqual([
      'Add to playthrough needs recordings of one game.',
    ]);
  });
});
