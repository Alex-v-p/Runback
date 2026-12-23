import {
  EnvironmentInjector,
  Injectable,
  computed,
  inject,
  runInInjectionContext,
  signal,
} from '@angular/core';

import { ApiClient } from '../api/api-client';
import type { components } from '../api/generated/schema';
import { Load, createLoad } from '../api/load';
import { FolderProblem, SourceFacts, SourceLine, sourceLine } from '../availability/source-line';

type Source = components['schemas']['SourceOut'];

type CheckUpPage = components['schemas']['CheckUpPage'];

export interface MenuSource {
  id: string;
  key: string;
  name: string;
  line: SourceLine;
  hasYears: boolean;
  checking: boolean;
}

/** What the menu shows of the library: the sources and the number of Check-up. */
@Injectable({ providedIn: 'root' })
export class MenuFacts {
  private readonly api = inject(ApiClient);

  private readonly injector = inject(EnvironmentInjector);

  private readonly loads = signal<{
    sources: Load<{ items: Source[] }>;
    checkUp: Load<CheckUpPage>;
  } | null>(null);

  /** Undefined until they are known, so that "No sources yet" is never a guess. */
  readonly sources = computed<MenuSource[] | undefined>(() =>
    this.loads()
      ?.sources.value()
      ?.items.map((source) => {
        const facts = sourceFacts(source);

        return {
          id: source.id,
          key: source.key,
          name: source.display_name,
          line: sourceLine(facts),
          hasYears: facts.years.length > 0,
          checking: facts.checking,
        };
      }),
  );

  // ASSUMPTION(BE15): the sum of the counts that /check-up gives now.
  readonly toDecide = computed(() => {
    const counts = this.loads()?.checkUp.value()?.counts ?? {};

    return Object.values(counts).reduce((sum: number, count) => sum + Number(count), 0);
  });

  /** Looks them up once; from then on they take part in the shared look. */
  start(): void {
    if (this.loads()) {
      return;
    }

    runInInjectionContext(this.injector, () => {
      this.loads.set({
        sources: createLoad(() => this.api.get<{ items: Source[] }>('/sources')),
        checkUp: createLoad(() => this.api.get<CheckUpPage>('/check-up', { limit: 1 })),
      });
    });
  }

  /** After signing in again: what failed for lack of a session is asked for once more. */
  reload(): void {
    this.loads()?.sources.reload();
    this.loads()?.checkUp.reload();
  }
}

// ASSUMPTION(BE2): the order of states comes from the health of a source and of its year folders.
const PROBLEMS: Readonly<Partial<Record<Source['health'], FolderProblem>>> = {
  offline: 'cantBeReached',
  denied: 'notAllowed',
  unverified: 'needsConfirmation',
  degraded: 'partlyAvailable',
};

export function sourceFacts(source: Source): SourceFacts {
  const { health, datasets, scan } = source;
  const wholeProblem =
    health === 'offline' ? 'cantBeReached' : health === 'denied' ? 'notAllowed' : null;

  const folderProblems: SourceFacts['folderProblems'] = datasets.flatMap((dataset) => {
    const problem = dataset.question
      ? 'needsConfirmation'
      : PROBLEMS[dataset.health as Source['health']];

    return problem ? [{ name: String(dataset.year ?? dataset.display_name), problem }] : [];
  });
  const ownProblem = PROBLEMS[health];

  if (ownProblem && folderProblems.length === 0) {
    folderProblems.push({ name: source.display_name, problem: ownProblem });
  }

  return {
    wholeProblem,
    folderProblems,
    checking: scan?.state === 'running' || scan?.state === 'queued',
    paused: scan?.state === 'paused',
    checkNotFinished: datasets.some(
      ({ last_scan }) => last_scan?.state === 'incomplete' || last_scan?.state === 'failed',
    ),
    years: datasets.flatMap(({ year }) => (year === null ? [] : [year])),
  };
}
