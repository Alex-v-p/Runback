/** Where the focus goes when a page opens or the owner comes back to one (rule 158). */

import { focusPageTitle } from '../keyboard/focus';
import type { Arrival, Spot } from './way-back';

const RINGED_MS = 8_000;

/** A list may still be loading when its page is back. */
const WAIT_FOR_ITEM_MS = 10_000;

/** After one of these the owner is busy, so nothing is scrolled or focused any more. */
const OWNER_EVENTS = ['keydown', 'pointerdown', 'wheel', 'touchstart', 'focusin'];

/** Returns how to stop waiting. */
export function focusArrival(arrival: Arrival, document: Document): () => void {
  const { data, newPage, number, spot } = arrival;

  if (spot?.item || spot?.key) {
    return focusItem(spot, document);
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

function focusItem(spot: Spot, document: Document): () => void {
  const ring = (item: HTMLElement) => {
    item.setAttribute('data-ringed', '');
    setTimeout(() => item.removeAttribute('data-ringed'), RINGED_MS);
  };

  const goTo = (item: HTMLElement) => {
    document.defaultView?.scrollTo?.({ top: spot.scrollY });
    item.focus({ preventScroll: true });
    ring(item);
  };

  const now = findItem(spot, document);

  if (now) {
    goTo(now);

    return () => {};
  }

  focusPageTitle(document);

  let ownerIsBusy = false;
  const noteOwner = () => (ownerIsBusy = true);

  // Only now, so the focus on the title above doesn't count.
  OWNER_EVENTS.forEach((name) => document.addEventListener(name, noteOwner, { capture: true }));

  const observer = new MutationObserver(() => {
    const item = findItem(spot, document);

    if (item) {
      stop();
      (ownerIsBusy ? ring : goTo)(item);
    }
  });
  const main = document.querySelector('main');

  if (main) {
    observer.observe(main, { childList: true, subtree: true });
  }

  const giveUp = setTimeout(() => stop(), WAIT_FOR_ITEM_MS);

  function stop(): void {
    clearTimeout(giveUp);
    observer.disconnect();
    OWNER_EVENTS.forEach((name) =>
      document.removeEventListener(name, noteOwner, { capture: true }),
    );
  }

  return stop;
}

/** The link that was used, inside its card where that is known; else the card itself. */
function findItem({ item: href, key }: Spot, document: Document): HTMLElement | null {
  const card = key
    ? [...document.querySelectorAll<HTMLElement>('main [data-roving-item]')].find(
        (each) => each.getAttribute('data-roving-item') === key,
      )
    : undefined;

  if (key && !card) {
    return null;
  }

  const within = card ?? document.querySelector('main');
  const links = [...(within?.querySelectorAll<HTMLElement>('a[href]') ?? [])];

  if (href !== null) {
    const link = [card, ...links].find((each) => each?.getAttribute('href') === href);

    return link ?? null;
  }

  // Opened from the menu of the card: its main control.
  const main = card?.querySelector<HTMLElement>('[data-roving]') ?? links[0];

  return main ?? card ?? null;
}
