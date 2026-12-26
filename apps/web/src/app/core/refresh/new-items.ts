/** A list never moves by itself: what is new is counted and shown only when asked for. */
export function countNewItems(shownIds: Iterable<string>, freshIds: Iterable<string>): number {
  const shown = new Set(shownIds);

  return [...freshIds].filter((id) => !shown.has(id)).length;
}
