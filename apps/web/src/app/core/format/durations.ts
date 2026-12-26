/** Positions, lengths and totals of time, written as rules 147, 181 and the S06 table say. */

const MINUTE_MS = 60_000;

const HOUR_MS = 3_600_000;

/** `0:09:12`: a place in a video. Hours are always shown. */
export function formatPosition(milliseconds: number): string {
  const totalSeconds = Math.floor(Math.max(0, milliseconds) / 1000);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor(totalSeconds / 60) % 60;
  const seconds = totalSeconds % 60;

  return `${hours}:${twoDigits(minutes)}:${twoDigits(seconds)}`;
}

export function formatLength(milliseconds: number | null): string {
  return milliseconds === null ? 'Length unknown' : formatPosition(milliseconds);
}

/** `1 h 27 min left`, rounded to the nearest minute and never a percentage. */
export function formatTimeLeft(millisecondsLeft: number): string {
  if (millisecondsLeft <= 0) {
    return 'watched';
  }

  if (millisecondsLeft < MINUTE_MS) {
    return 'less than 1 min left';
  }

  const totalMinutes = Math.round(millisecondsLeft / MINUTE_MS);
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;

  if (hours === 0) {
    return `${minutes} min left`;
  }

  return minutes === 0 ? `${hours} h left` : `${hours} h ${minutes} min left`;
}

/** The name of the blue line for a screen reader; the only place a percentage is used. */
export function formatWatchedShare(positionMs: number, lengthMs: number): string {
  const share = lengthMs > 0 ? Math.min(1, Math.max(0, positionMs / lengthMs)) : 0;

  return `${Math.round(share * 100)}% watched`;
}

/** `31 hours` for totals. */
export function formatHours(milliseconds: number): string {
  const hours = Math.round(milliseconds / HOUR_MS);

  if (hours === 0 && milliseconds > 0) {
    return 'less than 1 hour';
  }

  return hours === 1 ? '1 hour' : `${hours.toLocaleString('en-GB')} hours`;
}

/** `31 h`, for the years strip. */
export function formatShortHours(milliseconds: number): string {
  return `${Math.round(milliseconds / HOUR_MS).toLocaleString('en-GB')} h`;
}

function twoDigits(value: number): string {
  return String(value).padStart(2, '0');
}
