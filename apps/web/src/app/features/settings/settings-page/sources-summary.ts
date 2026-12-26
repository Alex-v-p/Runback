/** The line under Sources in the list of settings (A6b): the words and order of the menu. */

import type { components } from '../../../core/api/generated/schema';
import { SourceFacts, SourceLine, sourceLine } from '../../../core/availability/source-line';
import { sourceFacts } from '../../../core/navigation/menu-facts';

export type Source = components['schemas']['SourceOut'];

/** `demo` is null while the library isn't known: then only what is wrong can be said. */
export function sourcesSummary(sources: Source[], demo: boolean | null): SourceLine | null {
  if (sources.length === 0) {
    return { text: 'No sources yet', tone: 'muted', sign: null, needsWarning: false };
  }

  const facts = sources.map(sourceFacts);

  const line = sourceLine({
    wholeProblem: null,

    // A whole source that is away counts as one folder.
    folderProblems: facts.flatMap((each, index) => wholeOrFolders(each, sources[index])),
    checking:
      facts.some((each) => each.checking) ||
      sources.some((source) => source.scan?.state === 'queued'),
    paused: facts.some((each) => each.paused),

    // "Up to date" is only true once every source was checked completely.
    checkNotFinished:
      facts.some((each) => each.checkNotFinished) ||
      sources.some((source) => source.last_complete_scan_at === null),
    years: [],
  });

  // Nothing to report: count what there is.
  if (line.text !== '') {
    // A6b has one sign here: the triangle of what needs a look.
    return { ...line, sign: line.tone === 'warn' ? 'alert' : null };
  }

  if (demo === null) {
    return null;
  }

  const yearCount = facts.reduce((total, each) => total + each.years.length, 0);
  const counted = [countOf(sources.length, 'source')];

  if (yearCount > 0) {
    counted.push(countOf(yearCount, 'year'));
  }

  counted.push(demo ? 'made-up recordings' : 'up to date');

  return { ...line, text: counted.join(', ') };
}

function wholeOrFolders(facts: SourceFacts, source: Source): SourceFacts['folderProblems'] {
  return facts.wholeProblem
    ? [{ name: source.display_name, problem: facts.wholeProblem }]
    : facts.folderProblems;
}

function countOf(count: number, thing: string): string {
  return `${count} ${thing}${count === 1 ? '' : 's'}`;
}
