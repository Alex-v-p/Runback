/** Days as the owner types them for "Between two dates", and the words of a chosen range. */

const MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];

export const NOT_A_DATE = 'Type a date like 14 Dec 2026.';

export const NOT_YET = 'That day hasn’t come yet.';

export const END_BEFORE_START = 'The end is before the start.';

/** `2026-12-14` as "14 Dec 2026"; empty stays empty. */
export function shortDay(day: string): string {
  if (!day) {
    return '';
  }

  const [year, month, date] = day.split('-').map(Number);
  const name = MONTHS[month - 1];

  return `${date} ${name[0].toUpperCase()}${name.slice(1)} ${year}`;
}

/**
 * Reads "14 Dec 2026", "14-12-2026" or "14/12". Without a year it is the most recent such day that
 * isn't after today. Null when it is no day that exists.
 */
export function readDay(typed: string, today: string): string | null {
  const match = /^(\d{1,2})(?:[\s./-]+)(\d{1,2}|[a-z]{3,})(?:(?:[\s./-]+)(\d{4}))?$/i.exec(
    typed.trim(),
  );

  if (!match) {
    return null;
  }

  const [, date, monthText, yearText] = match;
  const month = /^\d/.test(monthText)
    ? Number(monthText)
    : MONTHS.indexOf(monthText.slice(0, 3).toLowerCase()) + 1;
  const thisYear = Number(today.slice(0, 4));
  let year = yearText ? Number(yearText) : thisYear;
  let day = dayOf(year, month, Number(date));

  if (!yearText && day !== null && day > today) {
    day = dayOf(--year, month, Number(date));
  }

  return day;
}

export function dayOf(year: number, month: number, date: number): string | null {
  const day = new Date(Date.UTC(year, month - 1, date));
  const exists = day.getUTCMonth() === month - 1 && day.getUTCDate() === date;

  return exists ? day.toISOString().slice(0, 10) : null;
}

/** "14 – 20 Dec 2026", "28 Nov – 3 Dec 2026", "From 14 Dec 2026", "Until 20 Dec 2026". */
export function rangeWords(from: string, to: string): string {
  if (!from) {
    return `Until ${shortDay(to)}`;
  }

  if (!to) {
    return `From ${shortDay(from)}`;
  }

  if (from === to) {
    return shortDay(from);
  }

  const [first, last] = [shortDay(from), shortDay(to)];

  if (from.slice(0, 7) === to.slice(0, 7)) {
    return `${first.split(' ')[0]} – ${last}`;
  }

  if (from.slice(0, 4) === to.slice(0, 4)) {
    return `${first.slice(0, -5)} – ${last}`;
  }

  return `${first} – ${last}`;
}
