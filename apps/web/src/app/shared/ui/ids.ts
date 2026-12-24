let lastId = 0;

/** An id that is unique on the page, for `aria-describedby` and labels. */
export function nextId(prefix: string): string {
  lastId += 1;

  return `${prefix}-${lastId}`;
}
