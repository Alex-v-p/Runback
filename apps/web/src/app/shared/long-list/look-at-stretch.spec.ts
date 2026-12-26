import { firstValueFrom, of } from 'rxjs';

import { lookAtStretch } from './look-at-stretch';

describe('lookAtStretch', () => {
  it('keeps the total that only the first part says, after more than one part', async () => {
    const all = Array.from({ length: 312 }, (_, index) => `line ${index}`);
    const answer = await firstValueFrom(
      lookAtStretch<string>({
        fetch: (cursor, limit) => {
          const from = Number(cursor ?? 0);
          const items = all.slice(from, from + limit);
          const end = from + items.length;

          return of({
            items,
            next_cursor: end < all.length ? String(end) : null,
            total: cursor === null ? all.length : null,
          });
        },
        idOf: (line) => line,
        cursor: '240',
        shownCount: 240,
        knownCount: 240,
      }),
    );

    expect(answer.items).toHaveLength(240);
    expect(answer.total).toBe(312);
  });
});
