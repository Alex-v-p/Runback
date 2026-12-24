/**
 * Trying and checking a source or year from a line about it (D0 14, 15). Step 12 connects it; until
 * then `isBuilt` is false and nothing may offer these.
 */

import { Injectable } from '@angular/core';

export interface CheckedPlace {
  sourceId: string;
  sourceKey: string;
  year?: string;
  name: string;
}

@Injectable({ providedIn: 'root' })
export class SourceChecks {
  readonly isBuilt: boolean = false;

  tryAgain(_place: CheckedPlace): void {
    // Nothing until step 12.
  }

  checkNow(_place: CheckedPlace): void {
    // Nothing until step 12.
  }

  checkRest(_place: CheckedPlace): void {
    // Nothing until step 12.
  }

  goOn(_place: CheckedPlace): void {
    // Nothing until step 12.
  }

  /** While "Trying…" is shown. */
  isTrying(_place: CheckedPlace): boolean {
    return false;
  }
}
