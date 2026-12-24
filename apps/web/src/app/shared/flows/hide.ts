/** Hide from library, and what it reaches (rule 387). */

import { Injectable } from '@angular/core';

import type { SubjectFile } from '../library/subject-file';

// ASSUMPTION(BE5b): the present call has no safe Undo, so nothing calls it yet: every Hide and
// Show in library again is greyed. Step 12 connects them.

export interface FileOfRecording {
  entryId: string;
}

/**
 * A row in Folders hides only that file. Everywhere else it is the whole recording with all its
 * files, as one action with one Undo.
 */
export function hideReach(
  place: 'folderRow' | 'elsewhere',
  chosen: FileOfRecording,
  allFiles: FileOfRecording[],
): string[] {
  const files = place === 'folderRow' ? [chosen] : allFiles;

  return files.map((file) => file.entryId);
}

export type HideReach = Parameters<typeof hideReach>[0];

/** Hides and shows again, each as one action with one Undo. */
@Injectable({ providedIn: 'root' })
export class HideFiles {
  /** False until step 12: the menus keep both entries greyed. */
  readonly isBuilt: boolean = false;

  hide(_files: SubjectFile[], _reach: HideReach, _changed?: () => void): void {
    // Nothing until step 12.
  }

  showAgain(_files: SubjectFile[], _reach: HideReach, _changed?: () => void): void {
    // Nothing until step 12.
  }
}
