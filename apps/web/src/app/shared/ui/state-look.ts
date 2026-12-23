/** How the signs and colours of `core/availability` are drawn. */

import type { StateSign, StateTone } from '../../core/availability/states';
import type { IconName } from './icon-paths';

export const SIGN_ICONS: Readonly<Record<StateSign, IconName>> = {
  check: 'check',
  clock: 'clock',
  hourglass: 'hourglass',
  pause: 'pause',
  alert: 'alert',
  question: 'question',
  layers: 'layers',
  folder: 'folder',
  power: 'power',
  'left-out': 'left-out',
  lock: 'lock',
  offline: 'offline',
  missing: 'missing',
  refresh: 'refresh',
  file: 'file',
  'to-end': 'to-end',
  moved: 'moved',
  'eye-off': 'eye-off',
};

export const TONE_TEXT: Readonly<Record<StateTone, string>> = {
  ok: 'text-ok',
  accent: 'text-accent',
  muted: 'text-muted',
  warn: 'text-warn',
  danger: 'text-danger',
};

/** The ground of a label that stands out; a muted one has none. */
export const TONE_GROUND: Readonly<Record<StateTone, string>> = {
  ok: 'bg-oksoft',
  accent: 'bg-accentsoft',
  muted: '',
  warn: 'bg-warnsoft',
  danger: 'bg-dangersoft',
};
