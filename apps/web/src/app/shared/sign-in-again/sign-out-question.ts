import { DOCUMENT } from '@angular/common';
import { Injectable, effect, inject, untracked } from '@angular/core';

import { Drafts } from '../../core/drafts/drafts';
import { takeAskedPage } from '../../core/session/require-session';
import { SessionState } from '../../core/session/session-state';
import { SharedDialogStack } from '../layers/shared-dialog';
import { SignOutDialog } from './sign-out-dialog';
import { tellOtherTabs } from './sign-out-elsewhere';

/** "Sign out without saving?", asked before this device signs out, and what follows signing out. */
@Injectable({ providedIn: 'root' })
export class SignOutQuestion {
  private readonly drafts = inject(Drafts);

  private readonly dialogs = inject(SharedDialogStack);

  private readonly document = inject(DOCUMENT);

  constructor() {
    const session = inject(SessionState);

    // Only once signing out has worked does the unsaved text leave this device (rule 189).
    effect(() => {
      if (!session.endedByOwner()) {
        return;
      }

      untracked(() => {
        this.drafts.removeAll();
        takeAskedPage(this.document);
        tellOtherTabs(this.document.defaultView);
      });
    });
  }

  /**
   * True: sign out. The dialog is in the first bundle: were it fetched here and missing, "Sign out"
   * could be pressed without anything being sent.
   */
  async ask(): Promise<boolean> {
    // The one typed last, from any tab.
    const [draft] = this.drafts.list();

    if (!draft) {
      return true;
    }

    const answer = await this.dialogs.show(SignOutDialog, unsavedLine(draft.subject));

    return answer === true;
  }
}

/** "Your note in Session 10.mp4 is not saved.", "The changes to a bookmark in … are not saved." */
export function unsavedLine(subject: string): string {
  return `${subject} ${subject.startsWith('The changes') ? 'are' : 'is'} not saved.`;
}
