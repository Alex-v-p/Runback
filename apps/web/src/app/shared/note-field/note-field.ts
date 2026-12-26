/** The note of a file or playthrough. Slice D2-P5 builds it; until then it draws nothing. */

import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';

export type NoteSubject =
  | { kind: 'file'; entryId: string; contentId: string | null }
  | { kind: 'playthrough'; playthroughId: string };

export type NoteState = 'saved' | 'saving' | 'notSaved';

@Component({
  selector: 'app-note-field',
  template: '',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class NoteField {
  readonly subject = input.required<NoteSubject>();

  /** How "Sign out without saving?" names it, such as "Session 10.mp4". */
  readonly name = input.required<string>();

  readonly label = input('Your note');

  /** False on a search card, which has its own heading. */
  readonly showHeading = input(true);

  readonly state = output<NoteState>();

  focus(): void {
    // Nothing to focus until the field is drawn.
  }
}
