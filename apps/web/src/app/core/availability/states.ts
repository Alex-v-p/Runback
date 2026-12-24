/**
 * The one set of words for the state of a source, year, folder, file or bookmark: label, colour and
 * sign (rule 22, board S08), and which one shows when several apply (rules 23 and 24).
 */

export type StateKey =
  | 'upToDate'
  | 'stillChecking'
  | 'nextInLine'
  | 'waiting'
  | 'paused'
  | 'checkNotFinished'
  | 'partlyAvailable'
  | 'notCheckedYet'
  | 'needsConfirmation'
  | 'sameFiles'
  | 'empty'
  | 'emptyConfirmed'
  | 'sourceRemoved'
  | 'leftOut'
  | 'notAllowed'
  | 'cantBeReached'
  | 'noLongerInFolder'
  | 'fileChanged'
  | 'stillRecording'
  | 'notReady'
  | 'couldntBeRead'
  | 'locked'
  | 'cantOpenHere'
  | 'afterEnd'
  | 'inDamagedPart'
  | 'damagedEnding'
  | 'perhapsMoved'
  | 'hidden';

/** `accent` is for what runs or only informs. */
export type StateTone = 'ok' | 'accent' | 'muted' | 'warn' | 'danger';

export type StateSign =
  | 'check'
  | 'clock'
  | 'hourglass'
  | 'pause'
  | 'alert'
  | 'question'
  | 'layers'
  | 'folder'
  | 'power'
  | 'left-out'
  | 'lock'
  | 'offline'
  | 'missing'
  | 'refresh'
  | 'file'
  | 'to-end'
  | 'moved'
  | 'eye-off';

export interface StateLook {
  label: string;
  tone: StateTone;
  sign: StateSign;
  /** A click can't show the file itself, or it is hidden. */
  dimsPicture: boolean;
}

export const STATES: Readonly<Record<StateKey, StateLook>> = {
  upToDate: look('Up to date', 'ok', 'check'),
  stillChecking: look('Still checking', 'accent', 'clock'),
  nextInLine: look('Next in line', 'muted', 'hourglass'),
  waiting: look('Waiting', 'warn', 'hourglass'),
  paused: look('Paused', 'muted', 'pause'),
  checkNotFinished: look('Check not finished', 'warn', 'alert'),
  partlyAvailable: look('Partly available', 'warn', 'alert'),
  notCheckedYet: look('Not checked yet', 'muted', 'question', true),
  needsConfirmation: look('Needs your confirmation', 'warn', 'alert', true),
  sameFiles: look('Same files as', 'muted', 'layers'),
  empty: look('Empty', 'muted', 'folder'),
  emptyConfirmed: look('Empty, confirmed by you', 'muted', 'folder'),
  sourceRemoved: look('Source no longer used', 'muted', 'power', true),
  leftOut: look('Left out by you', 'muted', 'left-out', true),
  notAllowed: look('Not allowed to read', 'warn', 'lock', true),
  cantBeReached: look('Can’t be reached', 'warn', 'offline', true),
  noLongerInFolder: look('No longer in its folder', 'warn', 'missing', true),
  fileChanged: look('This file changed', 'warn', 'refresh'),
  stillRecording: look('Still recording', 'accent', 'refresh'),
  notReady: look('Not ready yet', 'accent', 'clock'),
  couldntBeRead: look('Couldn’t be read', 'warn', 'alert', true),
  locked: look('Locked with a password', 'muted', 'lock'),
  cantOpenHere: look('Can’t be opened here', 'muted', 'file'),
  afterEnd: look('After the end of this version', 'muted', 'to-end', true),
  inDamagedPart: look('In a damaged part', 'danger', 'alert', true),
  damagedEnding: look('Damaged ending', 'danger', 'alert'),
  perhapsMoved: look('Perhaps moved here', 'accent', 'moved'),
  hidden: look('Hidden by you', 'muted', 'eye-off', true),
};

/** Rule 23: for files and bookmarks the first of these that applies is the one label. */
export const FILE_STATE_ORDER: readonly StateKey[] = [
  'sourceRemoved',
  'leftOut',
  'notAllowed',
  'cantBeReached',
  'noLongerInFolder',
  // ASSUMPTION(state-order): rule 23 doesn't name it; what is in doubt goes before what was read.
  'notCheckedYet',
  'fileChanged',
  'stillRecording',
  'notReady',
  // A file has only one of these three.
  'couldntBeRead',
  'locked',
  'cantOpenHere',
  'afterEnd',
  'inDamagedPart',
  'damagedEnding',
  'perhapsMoved',
  'hidden',
];

/** Rule 24: the same for one year. */
export const YEAR_STATE_ORDER: readonly StateKey[] = [
  'leftOut',
  'stillChecking',
  'notAllowed',
  'cantBeReached',
  'needsConfirmation',
  'waiting',
  'nextInLine',
  'paused',
  'checkNotFinished',
  'partlyAvailable',
  'notCheckedYet',
  'sameFiles',
  'emptyConfirmed',
  'empty',
  'upToDate',
];

/** All that apply, the one label first; Details lists them all. */
export function inOrder(states: Iterable<StateKey>, order: readonly StateKey[]): StateKey[] {
  const applying = new Set(states);

  return order.filter((state) => applying.has(state));
}

/**
 * The words of a state. `detail` is what some of them carry: the age of the last check, the time of
 * the next try, or the name of the other source.
 */
export function stateLabel(state: StateKey, detail?: string): string {
  const { label } = STATES[state];

  if (detail === undefined) {
    return label;
  }

  switch (state) {
    case 'upToDate':
      return `${label}, ${detail}`;
    case 'waiting':
      return `${label}, again at ${detail}`;
    case 'sameFiles':
      return `${label} ${detail}`;
    case 'cantBeReached':
      return `${label}, last seen ${detail}`;
    default:
      return label;
  }
}

function look(label: string, tone: StateTone, sign: StateSign, dimsPicture = false): StateLook {
  return { label, tone, sign, dimsPicture };
}
