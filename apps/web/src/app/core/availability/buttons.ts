/** The buttons that go with a state, the same on every page (rule 28). */

import type { StateKey } from './states';

export type StateAction =
  | 'whatToDo'
  | 'tryAgain'
  | 'checkRest'
  | 'checkAgain'
  | 'decideInSources'
  | 'tryNow'
  | 'goOn'
  | 'checkNow';

export const STATE_ACTION_LABELS: Readonly<Record<StateAction, string>> = {
  whatToDo: 'What to do',
  tryAgain: 'Try again',
  checkRest: 'Check the rest',
  checkAgain: 'Check again',
  decideInSources: 'Decide in Sources',
  tryNow: 'Try now',
  goOn: 'Go on',
  checkNow: 'Check now',
};

/** While trying, the button reads this for at most 10 seconds. */
export const TRYING_LABEL = 'Trying…';

export interface ButtonPlace {
  /** A row, a menu, or a message over the video with another button has room for one. */
  onlyOne?: boolean;
  inSources?: boolean;
  /** A file of 0 bytes. */
  emptyFile?: boolean;
  /** A PDF that is too large to read: trying would end the same. Its row has Open. */
  tooLargePdf?: boolean;
  /** A changed file that Runback has looked at again. */
  changeLookedAt?: boolean;
}

export function stateActions(state: StateKey, place: ButtonPlace = {}): StateAction[] {
  switch (state) {
    case 'cantBeReached':
    case 'notAllowed':
      return place.onlyOne ? ['tryAgain'] : ['whatToDo', 'tryAgain'];
    case 'checkNotFinished':
      return ['checkRest'];
    case 'needsConfirmation':
      return place.inSources || place.onlyOne ? ['checkAgain'] : ['checkAgain', 'decideInSources'];
    case 'waiting':
      return ['tryNow'];
    case 'paused':
      return ['goOn'];
    case 'fileChanged':
      return place.changeLookedAt ? [] : ['checkNow'];
    case 'stillRecording':
    case 'notCheckedYet':
      return ['checkNow'];
    case 'couldntBeRead':
      if (place.tooLargePdf) {
        return [];
      }

      return place.emptyFile ? ['checkAgain'] : ['tryAgain'];
    default:
      return [];
  }
}
