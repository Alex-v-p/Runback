/** Where the focus goes (rule 158); it is never lost to the top of the document. */

/** The title of the page, else the main area. */
export function focusPageTitle(document: Document): void {
  // On the phone the title stands in the top bar, outside the main part.
  const title =
    document.querySelector<HTMLElement>('main h1') ??
    document.querySelector<HTMLElement>('h1[data-page-title]') ??
    document.querySelector<HTMLElement>('main');

  if (!title) {
    return;
  }

  if (!title.hasAttribute('tabindex')) {
    title.setAttribute('tabindex', '-1');
  }

  title.focus({ preventScroll: true });
}

/** Before a pressed button leaves with its line: the focus goes to a place that stays. */
export function keepFocusIn(place: HTMLElement | null): void {
  if (!place?.contains(place.ownerDocument.activeElement)) {
    return;
  }

  if (!place.hasAttribute('tabindex')) {
    place.setAttribute('tabindex', '-1');
  }

  place.focus({ preventScroll: true });
}

/** Back to what opened a layer; if that is gone, to the title of the page. */
export function returnFocus(opener: Element | null | undefined, document: Document): void {
  if (opener instanceof HTMLElement && opener.isConnected && opener !== document.body) {
    opener.focus({ preventScroll: true });
  } else {
    focusPageTitle(document);
  }
}

/**
 * After an item left a list: the item now in its place, else the one before it, else the heading of
 * the list. `items` are those that are left and `index` is where the one that left stood.
 */
export function focusAfterRemoval(
  items: ArrayLike<HTMLElement>,
  index: number,
  heading: HTMLElement | null,
): void {
  const next = items[index] ?? items[items.length - 1] ?? heading;

  if (next) {
    next.focus();
  } else {
    focusPageTitle(document);
  }
}
