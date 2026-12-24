/** What the menu of a source does beyond leading to pages: Rename, Choose years, Stop using. */

import { Injectable } from '@angular/core';

import type { SourceActions } from '../menus/source-menu-provider';

@Injectable({ providedIn: 'root' })
export class SourceDialogs {
  /** Slice D4-T7 fills `rename`, `chooseYears` and `stopUsing`; without one its entry is absent. */
  readonly actions: SourceActions = {};
}
