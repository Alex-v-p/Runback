import { Injectable, computed, inject, signal } from '@angular/core';

import { BackCloses, BackHandle } from '../../core/navigation/back-closes';

import type { IconName } from '../ui/icon-paths';

export interface MenuEntry {
  id: string;
  label: string;
  icon?: IconName;
  /** The key shown beside it, which works on the item while no menu is open. */
  key?: string;
  /** Why it doesn't work now. An entry that never fits is left out instead. */
  reason?: string;
  /** Greyed where the boards give no words for it. */
  blocked?: boolean;
  checked?: boolean;
  danger?: boolean;
}

export type MenuItem = MenuEntry | 'divider';

export interface MenuRequest {
  items: MenuItem[];
  /** The name of the menu, and the title of the sheet on the phone. */
  title: string;
  /** What opened it; the focus returns there. */
  anchor: HTMLElement;
  /** Where the pointer was; without it the menu stands at the anchor. */
  point?: { x: number; y: number };
}

interface OpenMenu extends MenuRequest {
  answer: (id: string | null) => void;
}

/** Opens one menu at a time; the outlet on top draws it, so a menu also works inside a dialog. */
@Injectable({ providedIn: 'root' })
export class Menus {
  private readonly backCloses = inject(BackCloses);

  private backHandle: BackHandle | null = null;

  private readonly request = signal<OpenMenu | null>(null);

  private readonly outlets = signal<object[]>([]);

  readonly current = this.request.asReadonly();

  readonly topOutlet = computed(() => this.outlets().at(-1));

  /** Resolves with the chosen entry, or null when it was closed. */
  open(menu: MenuRequest): Promise<string | null> {
    this.close();

    this.backHandle = this.backCloses.register(() => {
      this.close();

      return true;
    });

    return new Promise((resolve) => this.request.set({ ...menu, answer: resolve }));
  }

  close(chosen: string | null = null): void {
    const open = this.request();

    this.request.set(null);

    const steppingBack = this.backHandle?.release() ?? null;

    this.backHandle = null;

    // What was chosen may navigate, so the step back comes first.
    if (steppingBack) {
      void steppingBack.then(() => open?.answer(chosen));
    } else {
      open?.answer(chosen);
    }
  }

  addOutlet(outlet: object): () => void {
    this.outlets.update((all) => [...all, outlet]);

    return () => this.outlets.update((all) => all.filter((each) => each !== outlet));
  }
}
