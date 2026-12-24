/** The line under a source in the menu and in Settings (rule 25, board S08). */

import type { StateSign, StateTone } from './states';

export type FolderProblem =
  'cantBeReached' | 'notAllowed' | 'needsConfirmation' | 'partlyAvailable';

export interface SourceFacts {
  /** The whole source is away or refused. */
  wholeProblem: 'cantBeReached' | 'notAllowed' | null;
  /** Folders with a problem; a year that is away counts as one. */
  folderProblems: { name: string; problem: FolderProblem }[];
  checking: boolean;
  paused: boolean;
  checkNotFinished: boolean;
  /** Years of the last complete check, in any order. */
  years: number[];
}

export interface SourceLine {
  text: string;
  tone: StateTone;
  sign: StateSign | null;
  /** Whether the warning button stands beside the source. */
  needsWarning: boolean;
}

export function sourceLine(facts: SourceFacts): SourceLine {
  if (facts.wholeProblem === 'cantBeReached') {
    return warning('Can’t be reached', 'offline');
  }

  if (facts.wholeProblem === 'notAllowed') {
    return warning('Not allowed to read', 'lock');
  }

  if (facts.folderProblems.length === 1) {
    return oneFolderLine(facts.folderProblems[0]);
  }

  if (facts.folderProblems.length > 1) {
    return warning(`${facts.folderProblems.length} folders need a look`, 'alert');
  }

  if (facts.checking) {
    return { text: 'Still checking', tone: 'accent', sign: 'clock', needsWarning: false };
  }

  if (facts.paused) {
    return { text: 'Paused', tone: 'muted', sign: 'pause', needsWarning: false };
  }

  if (facts.checkNotFinished) {
    return warning('Check not finished', 'alert');
  }

  return { text: yearRange(facts.years), tone: 'muted', sign: null, needsWarning: false };
}

/** `2024 – 2026`, or one year. */
function yearRange(years: number[]): string {
  if (years.length === 0) {
    return '';
  }

  const first = Math.min(...years);
  const last = Math.max(...years);

  return first === last ? String(first) : `${first} – ${last}`;
}

function oneFolderLine({ name, problem }: SourceFacts['folderProblems'][number]): SourceLine {
  switch (problem) {
    case 'cantBeReached':
      return warning(`${name} can’t be reached`, 'offline');
    case 'notAllowed':
      return warning(`Not allowed to read ${name}`, 'lock');
    case 'needsConfirmation':
      return warning(`${name} needs your confirmation`, 'alert');
    case 'partlyAvailable':
      return warning(`${name} is partly available`, 'alert');
  }
}

function warning(text: string, sign: StateSign): SourceLine {
  return { text, tone: 'warn', sign, needsWarning: true };
}
