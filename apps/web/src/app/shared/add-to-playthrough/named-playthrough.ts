/** What New playthrough and Join playthroughs share. */

/** `withThePage` (Organise): nothing is saved and no message shown; the page keeps the answer. */
export type PlaythroughSave = 'now' | 'withThePage';

export interface NamedPlaythrough {
  title: string;
  /** Of Join: the playthrough that was chosen to join. */
  otherId?: string;
  /** The change, when the dialog saved it. */
  eventId?: string;
}
