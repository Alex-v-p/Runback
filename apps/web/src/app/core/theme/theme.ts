import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, computed, effect, inject, signal } from '@angular/core';

import type { components } from '../api/generated/schema';

/** `system` is "Follow this device". */
export type ThemeChoice = components['schemas']['Preferences']['theme'];

type ShownTheme = 'dark' | 'light';

const STORAGE_KEY = 'runback.theme';

const CHOICES: readonly ThemeChoice[] = ['dark', 'light', 'system'];

/**
 * Puts the chosen theme on the document. The choice belongs to the account; this device remembers
 * the last one, so that signing in is shown in the same colours.
 */
@Injectable({ providedIn: 'root' })
export class Theme {
  private readonly document = inject(DOCUMENT);

  private readonly deviceQuery = this.document.defaultView?.matchMedia?.(
    '(prefers-color-scheme: light)',
  );

  private readonly deviceIsLight = signal(this.deviceQuery?.matches ?? false);

  // ASSUMPTION(BE1): the server answers `system` for a new account, but a new account is dark.
  // The account's preference is connected in a later step.
  private readonly chosen = signal<ThemeChoice>(this.remembered() ?? 'dark');

  readonly choice = this.chosen.asReadonly();

  readonly shown = computed<ShownTheme>(() => {
    const choice = this.chosen();

    if (choice !== 'system') {
      return choice;
    }

    return this.deviceIsLight() ? 'light' : 'dark';
  });

  constructor() {
    const followDevice = (event: MediaQueryListEvent) => this.deviceIsLight.set(event.matches);

    this.deviceQuery?.addEventListener('change', followDevice);

    inject(DestroyRef).onDestroy(() =>
      this.deviceQuery?.removeEventListener('change', followDevice),
    );

    effect(() => {
      this.document.documentElement.dataset['theme'] = this.shown();
    });
  }

  choose(choice: ThemeChoice): void {
    this.chosen.set(choice);

    try {
      this.document.defaultView?.localStorage.setItem(STORAGE_KEY, choice);
    } catch {
      // Storage can be full or blocked; the choice then holds for this tab only.
    }
  }

  private remembered(): ThemeChoice | null {
    try {
      const value = this.document.defaultView?.localStorage.getItem(STORAGE_KEY);

      return CHOICES.find((choice) => choice === value) ?? null;
    } catch {
      return null;
    }
  }
}
