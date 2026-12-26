/** The words of the list of devices (A2b) and of signing them out (A5). */

import type { components } from '../../../core/api/generated/schema';
import { formatClock, formatDay } from '../../../core/format/dates';

export type Device = components['schemas']['SignedInDevice'];

// "Correct to about 5 minutes": anything younger is now.
const JUST_NOW_MS = 5 * 60_000;

const DAY_MS = 24 * 60 * 60_000;

const NAMES_IN_QUESTION = 3;

export function deviceName(device: { label: string | null }): string {
  return device.label ?? 'Unknown browser';
}

export function isPhone(device: { label: string | null }): boolean {
  return /iPhone|iPad|Android/.test(device.label ?? '');
}

/** `Used today at 13:15`. */
export function usedWords(lastSeenAt: string, now: Date): string {
  const then = new Date(lastSeenAt);

  if (now.getTime() - then.getTime() < JUST_NOW_MS) {
    return 'Used just now';
  }

  const day = formatDay(then, now);

  if (day === formatDay(now, now)) {
    return `Used today at ${formatClock(then)}`;
  }

  // A day before the present one; a change of the clock can't skip a whole day.
  if (day === formatDay(new Date(now.getTime() - DAY_MS), now)) {
    return `Used yesterday at ${formatClock(then)}`;
  }

  return `Used ${day}`;
}

/** This device first; the server gives the others with the most recently used first. */
export function inOrder(devices: Device[]): Device[] {
  return [...devices].sort((a, b) => Number(b.current) - Number(a.current));
}

/** The question before several devices are signed out, naming at most three. */
export function otherDevicesQuestion(others: Device[]): string {
  const names = others.map(deviceName);
  let listed: string[] = names;

  if (names.length > NAMES_IN_QUESTION) {
    const rest = names.length - (NAMES_IN_QUESTION - 1);

    listed = [...names.slice(0, NAMES_IN_QUESTION - 1), `${rest} others`];
  }

  const written = `${listed.slice(0, -1).join(', ')} and ${listed.at(-1)}`;

  return `${written} need your password again. This device stays signed in. This can’t be undone.`;
}
