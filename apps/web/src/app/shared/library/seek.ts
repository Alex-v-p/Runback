/** Which small picture shows the place under the pointer. */

import type { components } from '../../core/api/generated/schema';

export type SeekSheets = components['schemas']['SeekSheets'];

// ASSUMPTION(seek-sheets): the API gives the columns of a sheet but not how many frames a full one
// holds; the worker makes them with 100.
const FRAMES_PER_SHEET = 100;

export type SeekFrame =
  /** No picture for this place yet: the still stays. */
  | { kind: 'none' }
  | { kind: 'damaged'; atMs: number }
  | {
      kind: 'frame';
      atMs: number;
      sheet: number;
      column: number;
      row: number;
      columns: number;
      rows: number;
    };

/** `share` is how far across the picture the pointer is, from 0 to 1. */
export function frameAt(sheets: SeekSheets, lengthMs: number, share: number): SeekFrame {
  const atMs = Math.min(1, Math.max(0, share)) * Math.max(0, lengthMs - 1);
  const position = Math.floor(atMs / sheets.interval_ms);
  const sheetIndex = Math.floor(position / FRAMES_PER_SHEET);
  const sheet = sheets.sheets.find((each) => each.index === sheetIndex);

  if (!sheet || sheet.state !== 'ready' || sheet.frames.length === 0) {
    return { kind: 'none' };
  }

  const cell = Math.min(position % FRAMES_PER_SHEET, sheet.frames.length - 1);
  const frameMs = sheet.frames[cell];

  if (frameMs === null) {
    return { kind: 'damaged', atMs };
  }

  return {
    kind: 'frame',
    atMs,
    sheet: sheet.index,
    column: cell % sheet.columns,
    row: Math.floor(cell / sheet.columns),
    columns: Math.min(sheet.columns, sheet.frames.length),
    rows: Math.ceil(sheet.frames.length / sheet.columns),
  };
}
