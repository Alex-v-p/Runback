/** Save this search, and Save changes of one that is open. */

import { Injectable } from '@angular/core';

import type { SearchQuery } from '../../core/addresses/addresses';
import { SharedDialog } from '../layers/shared-dialog';

export interface SaveSearchRequest {
  search: SearchQuery;
  suggestedName: string;
  changes?: { id: string; name: string };
}

export interface SavedSearch {
  id: string;
  name: string;
}

@Injectable({ providedIn: 'root' })
export class SaveSearch extends SharedDialog<SaveSearchRequest, SavedSearch> {
  // Slice D1-I fills this: () => import('./save-search-dialog').then((file) => file.SaveSearchDialog)
  protected override readonly load = null;

  /** Without a dialog. False: not saved. */
  saveChanges(_id: string, _search: SearchQuery): Promise<boolean> {
    return Promise.resolve(false);
  }
}
