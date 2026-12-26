import { Signal, WritableSignal, effect, inject, signal, untracked } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router } from '@angular/router';
import { filter } from 'rxjs';

import { SessionState } from '../../core/session/session-state';

/**
 * Whether a closed "Sign in again" is on screen. It comes back when a change is refused and on
 * another page; other filters on the same page are no other page. Needs an injection context.
 */
export function createReturningDialog(): WritableSignal<boolean> {
  const router = inject(Router);
  const refusals: Signal<number> = inject(SessionState).refusals;

  const shown = signal(true);

  let seen = untracked(refusals);
  let path = pathOf(router.url);

  effect(() => {
    if (refusals() !== seen) {
      seen = refusals();
      shown.set(true);
    }
  });

  router.events
    .pipe(
      filter((event) => event instanceof NavigationEnd),
      takeUntilDestroyed(),
    )
    .subscribe((event) => {
      const arrived = pathOf(event.urlAfterRedirects);

      if (arrived !== path) {
        path = arrived;
        shown.set(true);
      }
    });

  return shown;
}

function pathOf(url: string): string {
  return url.split(/[?#]/)[0];
}
