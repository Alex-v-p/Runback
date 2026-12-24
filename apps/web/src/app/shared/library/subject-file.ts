/** What a shared dialog or menu is about. */

import type { MediaKind } from './still';

/** Every id is a number of Runback, never a name; the server follows an older one of a joined file. */
export interface SubjectFile {
  entryId: string;
  /** Null for a picture, PDF or other file. */
  recordingId: string | null;
  contentId: string | null;
  name: string;
  kind: MediaKind;
  game: { id: string; title: string } | null;
  playthrough: { id: string; title: string } | null;
  source: { id: string; key: string; name: string };
  /** Inside the source, without the name of the file; empty directly in the source. */
  folder: string;
}
