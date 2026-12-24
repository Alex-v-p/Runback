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
}

export const BARE_PAGE: PageData = {
  frame: 'bare',
  width: 'page',
  top: 'brand',
};

/** The data of the page that a route leads to. */
export function pageData(root: ActivatedRouteSnapshot): PageData {
  let route = root;

  while (route.firstChild) {
    route = route.firstChild;
  }

  return 'frame' in route.data ? (route.data as PageData) : BARE_PAGE;
}
