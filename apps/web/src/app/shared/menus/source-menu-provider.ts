/** Gives the frame its menu of a source. */

import { Injectable, InjectionToken, inject } from '@angular/core';
import { Router } from '@angular/router';

import { addresses } from '../../core/addresses/addresses';
import type { MenuSource } from '../../core/navigation/menu-facts';
import { ServerStatus } from '../../core/server/server-status';
import type { SourceMenu } from '../../shell/source-menu';
import type { MenuItem } from '../layers/menus';
import { MenuHandlers, chooseEntry, offered } from './menu-parts';
import { SourceEntryId, sourceMenu } from './source-menu';

/**
 * What other features do with a source: Check now (step 12), and Rename, Choose years and Stop
 * using (D4). Until one is provided its entry is absent.
 */
export type SourceActions = Partial<
  Record<'checkNow' | 'rename' | 'chooseYears' | 'stopUsing', (source: MenuSource) => void>
>;

export const SOURCE_ACTIONS = new InjectionToken<SourceActions>('source actions', {
  providedIn: 'root',
  factory: () => ({}),
});

@Injectable({ providedIn: 'root' })
export class SourceMenuProvider implements SourceMenu {
  private readonly router = inject(Router);

  private readonly serverStatus = inject(ServerStatus);

  private readonly actions = inject(SOURCE_ACTIONS);

  items(source: MenuSource): MenuItem[] {
    const facts = {
      hasYears: source.hasYears,
      beingChecked: source.checking,
    };
    const items = sourceMenu(facts, { unreachable: this.serverStatus.isAway() });

    return offered(items, this.handlers(source));
  }

  chosen(source: MenuSource, entryId: string): void {
    chooseEntry(entryId, this.handlers(source));
  }

  private handlers(source: MenuSource): MenuHandlers<SourceEntryId> {
    const handlers: MenuHandlers<SourceEntryId> = {
      openInFolders: () => this.go(addresses.folder(source.key)),
      history: () => this.go(addresses.activity({ about: `source:${source.key}` })),
    };

    for (const [id, run] of Object.entries(this.actions)) {
      handlers[id as SourceEntryId] = () => run(source);
    }

    return handlers;
  }

  private go({ commands, queryParams }: ReturnType<typeof addresses.folder>): void {
    void this.router.navigate(commands, { queryParams });
  }
}
