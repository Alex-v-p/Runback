import { Injectable } from '@angular/core';

import { SharedDialog } from '../layers/shared-dialog';
import type { SubjectFile } from '../library/subject-file';

export interface FixGameRequest {
  about:
    | { kind: 'files'; files: SubjectFile[] } // 1 to 500
    | { kind: 'folder'; sourceId: string; sourceKey: string; path: string }
    | { kind: 'rule'; ruleId: string }; // Change… in Your game rules
  /** The game that is asked about, chosen beforehand; the answer still needs a press. */
  suggested?: { id: string; title: string };
  /** The press came from a question in Check-up, so the change carries X-Answered-From. */
  fromCheckUp?: boolean;
}

export interface FixGameResult {
  eventId: string;
  outcome: 'game' | 'notAGame' | 'unknown' | 'automatic';
  game: { id: string; title: string } | null;
  /** The owner took what Runback had found: "Confirmed by you", else "Set by you". */
  confirmed: boolean;
  changedFiles: number;
}

@Injectable({ providedIn: 'root' })
export class FixGame extends SharedDialog<FixGameRequest, FixGameResult> {
  // Slice D1-C fills this: () => import('./fix-game-dialog').then((file) => file.FixGameDialog)
  protected override readonly load = null;
}
