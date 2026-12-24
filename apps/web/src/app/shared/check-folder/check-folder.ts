/** Check this folder now. It asks for the check and says how it ended; it has no dialog. */

import { Injectable } from '@angular/core';

export interface CheckedFolder {
  sourceId: string;
  sourceKey: string;
  path: string;
  name: string;
}

@Injectable({ providedIn: 'root' })
export class CheckFolder {
  /** False until slice D1-J: callers then leave the entry out. */
  readonly isBuilt: boolean = false;

  run(_folder: CheckedFolder, _about?: () => HTMLElement | null): void {
    // Nothing until slice D1-J.
  }

  /** For the greyed button, "Checking…"; also after a reload. */
  isRunning(_folder: { sourceId: string; path: string }): boolean {
    return false;
  }
}
