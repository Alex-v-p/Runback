import { ChangeDetectionStrategy, Component, DestroyRef, inject, signal } from '@angular/core';

import { Announcer } from '../../../core/messages/announcer';
import { Clipboard } from '../../../core/messages/clipboard';
import { Icon } from '../../../shared/ui/icon';

const COMMAND = 'docker compose exec api python -m runback.auth.reset_code';

const TICK_FOR_MS = 2_000;

/** "How do I get a code?", with the command and its copy button (E04). */
@Component({
  selector: 'app-reset-help',
  imports: [Icon],
  template: `
    <h2 class="m-0 text-heading text-text">How do I get a code?</h2>

    <p class="m-0">
      You need to be at your server, or signed in to it. Your library and notes are safe.
    </p>

    <ol class="m-0 flex list-none flex-col gap-3.5 p-0">
      <li class="flex gap-3">
        <span [class]="numberClasses" aria-hidden="true">1</span>

        <span class="flex min-w-0 flex-1 flex-col gap-2">
          On your server, in the folder where you installed Runback, run this command.

          <span class="flex items-center gap-2 rounded-control border border-edge pl-3">
            <code class="min-w-0 flex-1 py-2 font-mono text-small text-text wrap-anywhere">
              {{ command }}
            </code>

            <button
              type="button"
              class="inline-flex size-11 shrink-0 cursor-pointer items-center justify-center
                rounded-control border-0 bg-transparent text-text"
              aria-label="Copy the command"
              (click)="copy()"
            >
              <app-icon [name]="copied() ? 'check' : 'copy'" [size]="18" />
            </button>
          </span>
        </span>
      </li>

      <li class="flex gap-3">
        <span [class]="numberClasses" aria-hidden="true">2</span>

        <span class="min-w-0 flex-1">It shows a code that works once, for 15 minutes.</span>
      </li>

      <li class="flex gap-3">
        <span [class]="numberClasses" aria-hidden="true">3</span>

        <span class="min-w-0 flex-1">Type that code below, with your new password.</span>
      </li>
    </ol>

    <p class="m-0">The same steps are in the installation guide.</p>
  `,
  host: { class: 'flex flex-col gap-3 text-control text-muted' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ResetHelp {
  private readonly clipboard = inject(Clipboard);

  private readonly announcer = inject(Announcer);

  protected readonly command = COMMAND;

  protected readonly numberClasses =
    'flex size-6 shrink-0 items-center justify-center rounded-full border border-edge text-small ' +
    'font-semibold text-text';

  protected readonly copied = signal(false);

  private tick: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    inject(DestroyRef).onDestroy(() => clearTimeout(this.tick));
  }

  protected async copy(): Promise<void> {
    // A refusal opens the dialog with the command to copy by hand.
    if (!(await this.clipboard.copy(COMMAND, 'command'))) {
      return;
    }

    this.copied.set(true);
    this.announcer.say('Copied');
    clearTimeout(this.tick);
    this.tick = setTimeout(() => this.copied.set(false), TICK_FOR_MS);
  }
}
