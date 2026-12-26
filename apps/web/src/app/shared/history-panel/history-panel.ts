/**
 * The history of one item over any page (rules 89, 90). The panel follows `history=` and `entry=`
 * in the address; slice D4-T11 builds it, and until then it draws nothing.
 */

import { ChangeDetectionStrategy, Component, Injectable, inject } from '@angular/core';
import { Router } from '@angular/router';

import { addresses } from '../../core/addresses/addresses';

/** A source and a year have no panel: their history is a filtered Activity. */
const WITHOUT_PANEL = /^(source|year):/;

@Injectable({ providedIn: 'root' })
export class ItemHistory {
  private readonly router = inject(Router);

  /** False until slice D4-T11: callers then leave the entry out. */
  readonly isBuilt: boolean = false;

  /** `about` as in rule 89, for example `file:<number>`. */
  open(about: string): void {
    if (WITHOUT_PANEL.test(about)) {
      const { commands, queryParams } = addresses.activity({ about });

      void this.router.navigate(commands, { queryParams });
    }
  }
}

@Component({
  selector: 'app-history-panel',
  template: '',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class HistoryPanel {}
