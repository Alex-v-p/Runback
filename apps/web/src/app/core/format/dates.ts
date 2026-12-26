/**
 * Dates, times and ages. Days follow the time zone of the server, whatever the device is set to.
 * The word order is fixed, so month names are not taken from the browser's locale data.
 */

import { computed, signal } from '@angular/core';

import type { components } from '../api/generated/schema';

export type RecordedDate = components['schemas']['RecordedDate'];

// Only until the server has said its own.
const DEFAULT_TIME_ZONE = 'Europe/Brussels';

const timeZone = signal(DEFAULT_TIME_ZONE);

const MONTHS = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December',
] as const;

/** `short` is for tight lists: `14 Mar 2024`. */
export type MonthStyle = 'long' | 'short';

interface CalendarTime {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
}

const zoneFormats = computed(() => formatsOf(timeZone()));

/** The zone that days and times are written in. One the browser doesn't know changes nothing. */
export function setTimeZone(zone: string): void {
  try {
    formatsOf(zone);
  } catch {
    return;
  }

  timeZone.set(zone);
}

/** `2026-12-23`, the day of a moment. */
export function calendarDay(instant: string | Date): string {
  const { year, month, day } = inZone(instant);

  return `${year}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
}

/** `Wednesday`. */
export function weekdayName(instant: string | Date): string {
  return zoneFormats().weekday.format(new Date(instant));
}

/** Calendar days from the day of `instant` to that of `now`: 1 is yesterday. */
export function daysAgo(instant: string | Date, now: Date): number {
  return dayNumber(inZone(now)) - dayNumber(inZone(instant));
}

function formatsOf(zone: string) {
  return {
    parts: new Intl.DateTimeFormat('en-GB', {
      timeZone: zone,
      year: 'numeric',
      month: 'numeric',
      day: 'numeric',
      hour: 'numeric',
      minute: 'numeric',
      hourCycle: 'h23',
    }),
    weekday: new Intl.DateTimeFormat('en-GB', { timeZone: zone, weekday: 'long' }),
  };
}

/** `14 March 2024`, for a moment in time. */
export function formatDate(instant: string | Date, style: MonthStyle = 'long'): string {
  return writeDate(inZone(instant), style);
}

/** `21:04`. */
export function formatClock(instant: string | Date): string {
  const { hour, minute } = inZone(instant);

  return `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`;
}

/** `22 December at 21:04`; the year is added when it is not the present one. */
/** "18 December", with the year when it is another one. */
export function formatDay(instant: string | Date, now: Date): string {
  const then = inZone(instant);
  const thisYear = then.year === inZone(now).year;

  return thisYear ? writeDayAndMonth(then, 'long') : writeDate(then, 'long');
}

export function formatDayAndClock(instant: string | Date, now: Date): string {
  const then = inZone(instant);
  const thisYear = then.year === inZone(now).year;
  const day = thisYear ? writeDayAndMonth(then, 'long') : writeDate(then, 'long');

  return `${day} at ${formatClock(instant)}`;
}

/**
 * The date of a recording. It is already local time, so it is not moved to another zone, and it
 * reads "Probably" unless the owner set or confirmed it.
 */
export function formatRecorded(recorded: RecordedDate | null, style: MonthStyle = 'long'): string {
  if (recorded === null) {
    return 'Date unknown';
  }

  const [year, month, day] = recorded.local.slice(0, 10).split('-').map(Number);
  const time = { year, month, day, hour: 0, minute: 0 };
  let written: string;

  if (recorded.precision === 'year') {
    written = String(year);
  } else if (recorded.precision === 'month') {
    written = `${monthName(month, style)} ${year}`;
  } else {
    written = writeDate(time, style);
  }

  return recorded.origin === 'owner' ? written : `Probably ${written}`;
}

/** `watched yesterday`, `watched 16 December` within the last 12 months, else with the year. */
export function formatWatched(instant: string | Date, now: Date): string {
  const then = inZone(instant);
  const today = inZone(now);
  const daysAgo = dayNumber(today) - dayNumber(then);

  if (daysAgo <= 0) {
    return 'watched today';
  }

  if (daysAgo === 1) {
    return 'watched yesterday';
  }

  const aYearBefore = Date.UTC(today.year - 1, today.month - 1, today.day);
  const withinAYear = Date.UTC(then.year, then.month - 1, then.day) > aYearBefore;

  return `watched ${withinAYear ? writeDayAndMonth(then, 'long') : writeDate(then, 'long')}`;
}

/** `just now`, `12 min ago`, `3 h ago`, `yesterday`, then the date. */
export function formatAge(instant: string | Date, now: Date): string {
  const minutes = Math.floor((now.getTime() - new Date(instant).getTime()) / 60_000);

  if (minutes < 1) {
    return 'just now';
  }

  if (minutes < 60) {
    return `${minutes} min ago`;
  }

  const daysAgo = dayNumber(inZone(now)) - dayNumber(inZone(instant));

  if (daysAgo === 0) {
    return `${Math.floor(minutes / 60)} h ago`;
  }

  return daysAgo === 1 ? 'yesterday' : formatDate(instant);
}

function inZone(instant: string | Date): CalendarTime {
  const parts = new Map(
    zoneFormats()
      .parts.formatToParts(new Date(instant))
      .map((part) => [part.type, Number(part.value)]),
  );

  return {
    year: parts.get('year') ?? 0,
    month: parts.get('month') ?? 1,
    day: parts.get('day') ?? 1,
    hour: parts.get('hour') ?? 0,
    minute: parts.get('minute') ?? 0,
  };
}

/** Days since 1970, so that two calendar days can be subtracted across changes of the clock. */
function dayNumber(time: CalendarTime): number {
  return Date.UTC(time.year, time.month - 1, time.day) / 86_400_000;
}

function monthName(month: number, style: MonthStyle): string {
  const name = MONTHS[month - 1];

  return style === 'short' ? name.slice(0, 3) : name;
}

function writeDayAndMonth(time: CalendarTime, style: MonthStyle): string {
  return `${time.day} ${monthName(time.month, style)}`;
}

function writeDate(time: CalendarTime, style: MonthStyle): string {
  return `${writeDayAndMonth(time, style)} ${time.year}`;
}
