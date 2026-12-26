import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  afterRenderEffect,
  computed,
  effect,
  inject,
  input,
  signal,
  untracked,
} from '@angular/core';

import { Announcer } from '../../core/messages/announcer';
import { Selecting } from '../../core/navigation/selecting';
import { ServerStatus } from '../../core/server/server-status';
import type { MenuHandlers } from '../menus/menu-parts';
import { Button } from '../ui/button';
import { Icon } from '../ui/icon';
import type { SelectableItem, Selection } from './selection';
import {
  SelectionActionId,
  selectionActions,
  selectionCount,
  selectionLines,
} from './selection-actions';

const SAYS_SAVING_AFTER_MS = 300;

/**
 * The bar under a list while it is being ticked; on the phone it stands in the place of the tabs.
 * A page with actions of its own (Saved, Check-up) gives no handlers and projects its buttons.
 */
@Component({
  selector: 'app-selection-bar',
  imports: [Button, Icon],
  templateUrl: './selection-bar.html',
  host: {
    class: 'sticky bottom-4 z-20 block phone:fixed phone:inset-x-0 phone:bottom-0',
    '[class.hidden]': '!selection().active()',
    '(keydown)': 'onKey($event)',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SelectionBar {
  readonly selection = input.required<Selection<SelectableItem>>();

  /** What the page can do; an action without one is absent, except the greyed ones. */
  readonly handlers = input<MenuHandlers<SelectionActionId>>({});

  readonly insideFolder = input(false);

  readonly withoutSuggestion = input(0);

  private readonly serverStatus = inject(ServerStatus);

  private readonly selecting = inject(Selecting);

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  private readonly document = inject(DOCUMENT);

  private readonly context = computed(() => ({
    unreachable: this.serverStatus.isAway(),
    tooMany: this.selection().tooMany(),
    insideFolder: this.insideFolder(),
    withoutSuggestion: this.withoutSuggestion(),
  }));

  protected readonly count = computed(() => selectionCount(this.selection().ticked()));

  protected readonly lines = computed(() =>
    selectionLines(this.selection().ticked(), this.context()),
  );

  protected readonly actions = computed(() =>
    selectionActions(this.selection().ticked(), this.context()).filter(
      (action) => action.blocked || action.id in this.handlers(),
    ),
  );

  protected readonly saysSaving = signal(false);

  protected readonly working = computed(() => this.selection().working());

  constructor() {
    const announcer = inject(Announcer);

    effect((onCleanup) => {
      if (!this.working()) {
        this.saysSaving.set(false);

        return;
      }

      const timer = setTimeout(() => this.saysSaving.set(true), SAYS_SAVING_AFTER_MS);

      onCleanup(() => clearTimeout(timer));
    });

    effect(() => {
      const count = this.count();

      if (this.selection().ticked().length > 0) {
        untracked(() => announcer.say(count));
      }
    });

    // The pressed action is gone while it saves, so the focus moves to Done, which stays.
    afterRenderEffect(() => {
      if (!this.working()) {
        return;
      }

      const focused = this.document.activeElement;

      if (!focused || focused === this.document.body || this.host.contains(focused)) {
        this.host.querySelector<HTMLElement>('[data-done]')?.focus();
      }
    });

    afterRenderEffect(() => {
      this.lines();
      this.actions();
      this.selecting.setBarHeight(this.selection().active() ? this.host.offsetHeight : 0);
    });

    inject(DestroyRef).onDestroy(() => this.selecting.setBarHeight(0));
  }

  protected run(id: SelectionActionId): void {
    this.handlers()[id]?.();
  }

  /** Arrows move between the actions. */
  protected onKey(event: KeyboardEvent): void {
    const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;

    if (step === 0) {
      return;
    }

    const buttons = [...this.host.querySelectorAll<HTMLElement>('[data-actions] button')];
    const from = buttons.indexOf(this.document.activeElement as HTMLElement);

    if (from >= 0) {
      event.preventDefault();
      buttons[(from + step + buttons.length) % buttons.length].focus();
    }
  }
}
