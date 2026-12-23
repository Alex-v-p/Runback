/** Where a bookmark stands, as the sentences about it say it: "at 1:12:36", "on page 2". */

import { formatPosition } from '../../core/format/durations';

export interface BookmarkPlace {
  target: 'moment' | 'file' | 'page';
  positionMs?: number | null;
  page?: number | null;
  fileName: string;
}

export function placeWords({ target, positionMs, page, fileName }: BookmarkPlace): string {
  if (target === 'moment' && positionMs != null) {
    return `at ${formatPosition(positionMs)}`;
  }

  return target === 'page' && page != null ? `on page ${page}` : `on ${fileName}`;
}
