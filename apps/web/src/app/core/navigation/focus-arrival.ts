/** Where the focus goes when a page opens or the owner comes back to one (rule 158). */

import { focusPageTitle } from '../keyboard/focus';
import type { Arrival, Spot } from './way-back';

const RINGED_MS = 8_000;

/** A list may still be loading when its page is back. */
const WAIT_FOR_ITEM_MS = 10_000;

/** Returns how to stop waiting. */
export function focusArrival(arrival: Arrival, document: Document): () => void {
  const { data, newPage, number, spot } = arrival;

  if (spot?.item) {
    return focusItem(spot, spot.item, document);
  }

  // Other filters or tabs of the same page leave the focus where it is.
  if (!newPage && number !== 1) {
    return () => {};
  }

  const searchBox = data.search
    ? document.querySelector<HTMLElement>('[data-search-box]')
    : undefined;

  if (searchBox) {
    searchBox.focus();
  } else {
    focusPageTitle(document);
  }

  return () => {};
}

function focusItem(spot: Spot, href: string, document: Document): () => void {
  const find = () =>
    [...document.querySelectorAll<HTMLElement>('main a[href]')].find(
      (link) => link.getAttribute('href') === href,
    );

  const ring = (link: HTMLElement) => {
    document.defaultView?.scrollTo?.({ top: spot.scrollY });
    link.focus({ preventScroll: true });
    link.setAttribute('data-ringed', '');
    setTimeout(() => link.removeAttribute('data-ringed'), RINGED_MS);
  };

  const now = find();

  if (now) {
    ring(now);

    return () => {};
  }

  focusPageTitle(document);

  const observer = new MutationObserver(() => {
    const link = find();

    if (link) {
      observer.disconnect();
      ring(link);
    }
  });
  const main = document.querySelector('main');

  if (main) {
    observer.observe(main, { childList: true, subtree: true });
  }

  const giveUp = setTimeout(() => observer.disconnect(), WAIT_FOR_ITEM_MS);

  return () => {
    clearTimeout(giveUp);
    observer.disconnect();
  };
}
