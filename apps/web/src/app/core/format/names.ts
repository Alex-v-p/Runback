/** File and folder names, which appear exactly as stored, except where one is too long to fit. */

const ELLIPSIS = '…';

/** The share of a shortened name that is its start; the rest shows number and ending. */
const START_SHARE = 0.25;

const MINIMUM_START = 4;

/**
 * Replaces the middle of a long name by "…", keeping its start, number and ending (S08). A number
 * is never cut in two, so the result can be a little longer than `maxLength`.
 */
export function shortenName(name: string, maxLength: number): string {
  const characters = Array.from(name);

  if (characters.length <= maxLength) {
    return name;
  }

  const startLength = Math.max(MINIMUM_START, Math.round(maxLength * START_SHARE));
  let endFrom = characters.length - Math.max(1, maxLength - startLength - 1);

  endFrom = startOfNumber(characters, endFrom);

  // The digit of an ending such as ".mp4" is not the number of the file.
  const stem = characters.slice(0, extensionStart(characters));
  const keptDigit = stem.slice(0, startLength).some(isDigit) || stem.slice(endFrom).some(isDigit);

  // The only number sits in the middle: keep everything from it on.
  if (!keptDigit) {
    const lastDigit = lastDigitIndex(stem);

    if (lastDigit >= startLength) {
      endFrom = startOfNumber(characters, lastDigit);
    }
  }

  if (endFrom <= startLength + 1) {
    return name;
  }

  const start = characters.slice(0, startLength).join('').trimEnd();
  const end = characters.slice(endFrom).join('');

  return `${start}${ELLIPSIS}${end}`;
}

/** `Recordings / 2024 / Terraria / Run A`. */
export function formatFolderLine(sourceName: string, folderPath: string): string {
  return [sourceName, ...folderPath.split('/').filter(Boolean)].join(' / ');
}

/** `Terraria, Field notes.pdf, page 2`: a line that names a file by game and name (rule 180). */
export function formatGameAndName(game: string | null, name: string, page?: number): string {
  return [game, name, page === undefined ? null : `page ${page}`].filter(Boolean).join(', ');
}

function extensionStart(characters: string[]): number {
  const dot = characters.lastIndexOf('.');

  return dot > 0 ? dot : characters.length;
}

function lastDigitIndex(characters: string[]): number {
  let index = characters.length - 1;

  while (index >= 0 && !isDigit(characters[index])) {
    index -= 1;
  }

  return index;
}

function startOfNumber(characters: string[], index: number): number {
  let from = index;

  while (from > 0 && isDigit(characters[from]) && isDigit(characters[from - 1])) {
    from -= 1;
  }

  return from;
}

function isDigit(character: string): boolean {
  return character >= '0' && character <= '9';
}
