import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';

import { AccountSettings } from '../../core/account/account-settings';
import { KeyRow, Shortcuts } from '../../core/keyboard/shortcuts';
import { ServerStatus } from '../../core/server/server-status';
import { Switch } from '../ui/switch';
import { Dialog } from './dialog';

const EVERYWHERE: KeyRow[] = [
  { words: 'Quick open', keys: ['Ctrl', 'K'] },
  { words: 'Go to the search box', keys: ['/'] },
  { words: 'Undo, from the newest message', keys: ['Ctrl', 'Z'] },
  { words: 'Go to the newest message', keys: ['F8'] },
  { words: 'Open or press', keys: ['Enter'] },
  { words: 'Select in a list, press a button', keys: ['Space'] },
  { words: 'Open the menu of the item', keys: ['Shift', 'F10'] },
  { words: 'Close what is on top', keys: ['Esc'] },
  { words: 'Show this list', keys: ['?'] },
];

/** "Keyboard shortcuts": the keys of the page first, then "Everywhere" (rule 156). */
@Component({
  selector: 'app-key-list',
  imports: [Dialog, Switch],
  template: `
    <app-dialog heading="Keyboard shortcuts" width="keys" (closed)="shortcuts.closeList()">
      <div class="grid gap-x-8 gap-y-4 desktop:grid-cols-2">
        @for (group of groups(); track group.title) {
          <section>
            <h3 class="text-small font-semibold text-muted">{{ group.title }}</h3>

            <dl>
              @for (row of group.rows; track row.words) {
                <div
                  class="flex min-h-10 flex-wrap items-center justify-between gap-x-4 gap-y-1 border-b border-line py-1"
                >
                  <dt>{{ row.words }}</dt>

                  <dd class="ml-auto flex flex-wrap gap-1">
                    @for (key of row.keys; track key) {
                      <kbd
                        class="rounded-length border border-edge px-1.5 text-small font-semibold"
                        >{{ key }}</kbd
                      >
                    }
                  </dd>
                </div>
              }
            </dl>
          </section>
        }
      </div>

      <app-switch
        label="Use single-key shortcuts"
        help="Turn this off if letters set things off by accident. Tab, arrows, Space, Enter, Esc, Home, End, Page Up, Page Down, Del and keys with Ctrl or Alt always work."
        [on]="shortcuts.singleKeys()"
        [blocked]="serverStatus.isAway() ? 'Runback can’t be reached' : ''"
        (onChange)="account.change({ single_keys: $event })"
      />
    </app-dialog>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class KeyList {
  protected readonly shortcuts = inject(Shortcuts);

  protected readonly account = inject(AccountSettings);

  protected readonly serverStatus = inject(ServerStatus);

  protected readonly groups = computed(() => {
    const page = this.shortcuts.pageKeys();
    const everywhere = { title: 'Everywhere', rows: EVERYWHERE };

    return page
      ? [{ title: `On this page: ${page.page}`, rows: page.rows }, everywhere]
      : [everywhere];
  });
}
