import { Injectable, effect, inject, signal, untracked } from '@angular/core';

import { BackCloses, BackHandle } from '../../core/navigation/back-closes';
import { WindowSize } from '../../core/navigation/window-size';
import type { IconName } from '../ui/icon-paths';
import { createOutletStack } from './outlet-stack';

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

  private readonly outlets = createOutletStack();

  readonly current = this.request.asReadonly();

  readonly topOutlet = this.outlets.top;

  readonly addOutlet = this.outlets.add;

  constructor() {
    const { phone } = inject(WindowSize);
    let wasPhone = untracked(phone);

    // Another form of menu, and its place is no longer right. Runs before the view follows.
    effect(() => {
      if (phone() !== wasPhone) {
        wasPhone = phone();
        untracked(() => this.close());
      }
    });
  }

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
    this.backHandle?.release();
    this.backHandle = null;
    open?.answer(chosen);
  }
}
