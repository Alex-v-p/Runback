import { ChangeDetectionStrategy, Component, input, model } from '@angular/core';

import { nextId } from './ids';

/** A switch with its words; the whole row reacts. */
@Component({
  selector: 'app-switch',
  template: `
    <button
      type="button"
      role="switch"
      class="flex min-h-11 w-full cursor-pointer items-center gap-4 rounded-control border-0
        bg-transparent p-0 text-left text-text"
      [attr.aria-checked]="on()"
      [attr.aria-disabled]="reason() ? 'true' : null"
      [attr.aria-labelledby]="id + '-label'"
      [attr.aria-describedby]="help() || reason() ? id + '-help' : null"
      (click)="toggle()"
    >
      <span
        class="inline-flex h-6.5 w-11 shrink-0 items-center rounded-full border p-0.5"
        [class]="on() ? 'justify-end border-accent bg-accent' : 'justify-start border-edge bg-side'"
        aria-hidden="true"
      >
        <span class="size-4.5 rounded-full" [class]="on() ? 'bg-bg' : 'bg-edge'"></span>
      </span>

      <span class="min-w-0 flex-1">
        <span class="block text-body font-semibold" [id]="id + '-label'">{{ label() }}</span>

        @if (help() || reason()) {
          <span class="block text-small text-muted" [id]="id + '-help'">
            {{ reason() || help() }}
          </span>
        }
      </span>
    </button>
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Switch {
  readonly label = input.required<string>();

  readonly help = input('');

  readonly reason = input('', { alias: 'blocked' });

  readonly on = model.required<boolean>();

  protected readonly id = nextId('switch');

  protected toggle(): void {
    if (!this.reason()) {
      this.on.set(!this.on());
    }
  }
}
