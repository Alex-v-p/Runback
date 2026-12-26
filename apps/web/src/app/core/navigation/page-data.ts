import { ActivatedRouteSnapshot } from '@angular/router';

/** What a route tells the frame about its page. */
export interface PageData {
  /** `narrow`: the menu of 88 px at every width and no search box. `bare`: no menu at all. */
  frame: 'menu' | 'narrow' | 'bare';
  /** How far the page grows in a wide window (rule 176). */
  width: 'page' | 'wide' | 'full';
  /** On the phone: the name of Runback with search and menu, or an arrow back. */
  top: 'brand' | 'back';
  /** A game, playthrough, folder or file: the line back stays on it (rule 79). */
  follows?: boolean;
  /** A page the line back can lead to; `title` uses the title of the page (rule 78). */
  backTo?: 'title' | (string & {});
  folder?: boolean;
  search?: boolean;
  /**
   * Names a page that has several addresses, by the path they all start with, such as Activity and
   * one of its entries.
   */
  severalAddresses?: string;
}

export const BARE_PAGE: PageData = {
  frame: 'bare',
  width: 'page',
  top: 'brand',
};

/**
 * Whether both paths show the page of `data`, so that going from one to the other opens no new page.
 * On the phone each of several addresses is a page of its own.
 */
export function isSamePage(data: PageData, from: string, to: string, isPhone: boolean): boolean {
  if (from === to) {
    return true;
  }

  const root = data.severalAddresses;

  return (
    !isPhone && !!root && [from, to].every((path) => path === root || path.startsWith(`${root}/`))
  );
}

/** The data of the page that a route leads to. */
export function pageData(root: ActivatedRouteSnapshot): PageData {
  let route = root;

  while (route.firstChild) {
    route = route.firstChild;
  }

  return 'frame' in route.data ? (route.data as PageData) : BARE_PAGE;
}
