/** Where Decide in Sources leads. Nobody else works out this address. */

import { Address, addresses } from '../../core/addresses/addresses';

export interface YearToDecide {
  sourceKey: string;
  year: number | 'other';
  /** Being read or held by the check that runs now. */
  inCheck: boolean;
  /** Runback can't read a folder in it. */
  hasUnreadableFolder: boolean;
  /** The question in Check-up; null while the page doesn't know it. */
  questionId: string | null;
}

// Slice D4-T6 adds the shorter way to the question in Check-up, for a year in a check whose folders
// can all be read. The year stands in Sources too, so this address is always right to open.
export function decideInSources(year: YearToDecide): Address {
  return addresses.sources(year.sourceKey, year.year);
}

/** On its own card in Check-up the button is absent while the check holds the year. */
export function decideShown(year: YearToDecide, place: 'page' | 'checkUpCard'): boolean {
  const leadsToCheckUp = year.inCheck && !year.hasUnreadableFolder;

  return !(place === 'checkUpCard' && leadsToCheckUp);
}
