/** How the picture of a year or folder looks under a state (board S08). */

import type { StateKey } from '../../core/availability/states';

export type FolderPictureLook = 'full' | 'dimmed' | 'sign';

const SIGN_ONLY: ReadonlySet<StateKey> = new Set([
  'leftOut',
  'notCheckedYet',
  'empty',
  'emptyConfirmed',
]);

const DIMMED: ReadonlySet<StateKey> = new Set(['cantBeReached', 'needsConfirmation', 'notAllowed']);

export function folderPictureLook(state: StateKey | null, hasPicture: boolean): FolderPictureLook {
  if (!hasPicture || (state && SIGN_ONLY.has(state))) {
    return 'sign';
  }

  return state && DIMMED.has(state) ? 'dimmed' : 'full';
}
