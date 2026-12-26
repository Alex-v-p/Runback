/**
 * The menu of a file with a problem (board R9). Slice D4-T8 fills it; until then it is empty and
 * there is no main button.
 */

import { Injectable } from '@angular/core';

import type { StateKey } from '../../core/availability/states';
import type { MenuItem } from '../layers/menus';
import type { SubjectFile } from '../library/subject-file';

export type ProblemEntryId = 'tryAgain' | 'lookForItAgain' | 'takeOffTheList' | 'leaveIt';

/** One of the reasons on R9; slice D4-T8 lists them here. */
export type ProblemReason = string;

export interface ProblemFacts {
  file: SubjectFile;
  reason: ProblemReason;
  sizeBytes: number | null;
  states: StateKey[];
}

export function problemMenu(
  _facts: ProblemFacts,
  _place: { unreachable: boolean; inCheckUp?: boolean },
): MenuItem[] {
  return [];
}

/** The one button of the row. */
export function mainAction(_facts: ProblemFacts): ProblemEntryId | null {
  return null;
}

/** One function per entry, each with its own message and Undo. */
@Injectable({ providedIn: 'root' })
export class ProblemActions {
  tryAgain(_file: SubjectFile, _changed?: () => void): void {
    // Nothing until slice D4-T8; the menu offers no entry.
  }

  lookForItAgain(_file: SubjectFile, _changed?: () => void): void {
    // As above.
  }

  takeOffTheList(_file: SubjectFile, _changed?: () => void): void {
    // As above.
  }

  leaveIt(_file: SubjectFile, _changed?: () => void): void {
    // As above.
  }
}
