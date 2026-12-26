import { ChangeDetectionStrategy, Component, DestroyRef, inject, signal } from '@angular/core';

import { AccountSettings } from '../../../core/account/account-settings';
import { UNREACHABLE_REASON } from '../../../core/availability/reasons';
import { Shortcuts } from '../../../core/keyboard/shortcuts';
import { Announcer } from '../../../core/messages/announcer';
import { ServerStatus } from '../../../core/server/server-status';
import { Button } from '../../../shared/ui/button';
import { Icon } from '../../../shared/ui/icon';
import { Switch } from '../../../shared/ui/switch';

export type SwitchName = 'single_keys' | 'keep_messages';

export const SAVED_SHOWN_MS = 3_000;

/** The two switches of the account and Show all keys. */
@Component({
  selector: 'app-keyboard-section',
  imports: [Button, Icon, Switch],
  template: `
    <div class="flex flex-col gap-5">
      <div class="flex flex-wrap items-center gap-x-4 gap-y-3">
        <app-switch
          class="min-w-0 flex-1 basis-64"
          label="Use single-key shortcuts"
          help="Turn this off if letters set things off by accident. Tab, arrows, Space, Enter, Esc, Home, End, Page Up, Page Down, Del and keys with Ctrl or Alt always work."
          [on]="account.values().single_keys"
          [blocked]="away()"
          (onChange)="change('single_keys', $event)"
        />

        @if (saved() === 'single_keys') {
          <span class="flex items-center gap-1 text-small font-semibold text-ok">
            <app-icon name="check" [size]="15" />

            Saved
          </span>
        }

        <button appButton type="button" class="phone:w-full" (click)="shortcuts.showList()">
          Show all keys
        </button>
      </div>

      <div class="flex flex-wrap items-center gap-x-4 gap-y-3">
        <app-switch
          class="min-w-0 flex-1 basis-64"
          label="Keep messages until I close them"
          help="Undo and other buttons then stay as long as you like."
          [on]="account.values().keep_messages"
          [blocked]="away()"
          (onChange)="change('keep_messages', $event)"
        />

        @if (saved() === 'keep_messages') {
          <span class="flex items-center gap-1 text-small font-semibold text-ok">
            <app-icon name="check" [size]="15" />

            Saved
          </span>
        }
      </div>
    </div>
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class KeyboardSection {
  protected readonly account = inject(AccountSettings);

  protected readonly shortcuts = inject(Shortcuts);

  private readonly announcer = inject(Announcer);

  private readonly serverStatus = inject(ServerStatus);

  /** The switch that was saved just now. */
  protected readonly saved = signal<SwitchName | null>(null);

  private timer: ReturnType<typeof setTimeout> | undefined;

  /** Only the newest press may say "Saved". */
  private presses = 0;

  constructor() {
    inject(DestroyRef).onDestroy(() => clearTimeout(this.timer));
  }

  protected away(): string {
    return this.serverStatus.isAway() ? UNREACHABLE_REASON : '';
  }

  protected async change(name: SwitchName, on: boolean): Promise<void> {
    const press = ++this.presses;

    clearTimeout(this.timer);
    this.saved.set(null);

    // A switch that isn't saved goes back by itself, and a message says so.
    const isSaved = await this.account.change({ [name]: on });

    if (press !== this.presses) {
      return;
    }

    clearTimeout(this.timer);
    this.saved.set(isSaved ? name : null);

    if (isSaved) {
      this.announcer.say('Saved');
      this.timer = setTimeout(() => this.saved.set(null), SAVED_SHOWN_MS);
    }
  }
}
