import { SeekSheets, frameAt } from './seek';

describe('frameAt', () => {
  const frames = Array.from({ length: 100 }, (_, index) => (index === 50 ? null : index * 1000));
  const sheets: SeekSheets = {
    interval_ms: 1000,
    sheets: [
      { index: 0, state: 'ready', columns: 10, frame_width: 192, frame_height: 108, frames },
      {
        index: 1,
        state: 'running',
        columns: 10,
        frame_width: null,
        frame_height: null,
        frames: [],
      },
    ],
  };

  const length = 200_000;

  it('finds the cell for the place under the pointer', () => {
    expect(frameAt(sheets, length, 0.0625)).toMatchObject({ sheet: 0, column: 2, row: 1 });
  });

  it('shows damage as damage and a missing picture as nothing', () => {
    expect(frameAt(sheets, length, 0.2501).kind).toBe('damaged');
    expect(frameAt(sheets, length, 0.75).kind).toBe('none');
  });
});
