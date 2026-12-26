/** The name of the thing in `about`, from a line about it: the chip reads it. */

import type { components } from '../../../../core/api/generated/schema';

type Line = components['schemas']['ActivityListItem'];

interface Named {
  id?: string;
  key?: string;
  name: string;
  path?: string;
}

/** Without a line about it yet, the chip says what kind of thing it is. */
const KIND_WORDS: Readonly<Record<string, string>> = {
  game: 'Game',
  playthrough: 'Playthrough',
  file: 'File',
  search: 'Saved search',
  rule: 'Rule',
  folder: 'Folder',
  source: 'Source',
  year: 'Year',
};

export function aboutName(about: string, lines: readonly Line[]): string {
  const [kind, value = ''] = [
    about.slice(0, about.indexOf(':')),
    about.slice(about.indexOf(':') + 1),
  ];

  // A year and a folder say their own name.
  if (kind === 'year' && value.endsWith('/other')) {
    return 'Other';
  }

  if (kind === 'year' || kind === 'folder') {
    return value.split('/').filter(Boolean).at(-1) ?? KIND_WORDS[kind];
  }

  for (const line of lines) {
    if (kind === 'search' && line.target_id === value && line.target_label) {
      return line.target_label;
    }

    const named = line.context?.[kind] as Named | undefined;

    if (named && (named.id === value || named.key === value)) {
      return named.name;
    }
  }

  return KIND_WORDS[kind] ?? 'Anything';
}
