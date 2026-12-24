/** `1,204`. */
export function formatCount(count: number): string {
  return count.toLocaleString('en-GB');
}

/** `1 recording`, `2,480 items`. */
export function formatCounted(count: number, one: string, many = `${one}s`): string {
  return `${formatCount(count)} ${count === 1 ? one : many}`;
}

// ASSUMPTION(size-units): 1 KB is 1024 bytes, as NAS and desktop file browsers show it.
const SIZE_STEP = 1024;

const SIZE_UNITS = ['B', 'KB', 'MB', 'GB', 'TB'] as const;

/** `72 B`, `71 KB`, `2.1 MB`, `312 MB`, `4.53 GB`. */
export function formatSize(bytes: number): string {
  let value = bytes;
  let unit = 0;

  // The written number counts: 1023.6 KB would read "1024 KB".
  while (
    unit < SIZE_UNITS.length - 1 &&
    Number(value.toFixed(decimalsFor(value, unit))) >= SIZE_STEP
  ) {
    value /= SIZE_STEP;
    unit += 1;
  }

  return `${value.toFixed(decimalsFor(value, unit))} ${SIZE_UNITS[unit]}`;
}

function decimalsFor(value: number, unit: number): number {
  if (SIZE_UNITS[unit] === 'GB' || SIZE_UNITS[unit] === 'TB') {
    return 2;
  }

  return SIZE_UNITS[unit] === 'MB' && value < 10 ? 1 : 0;
}
