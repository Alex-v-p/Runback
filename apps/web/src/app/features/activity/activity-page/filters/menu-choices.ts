/** The rows of a filter menu: one choice, or with `several` a tick each and Clear below. */

import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  afterNextRender,
  inject,
  input,
  output,
} from '@angular/core';

import { Icon } from '../../../../shared/ui/icon';

export interface MenuChoice {
  value: string;
  label: string;
}

@Component({
  selector: 'app-menu-choices',
  imports: [Icon],
  template: `
    @for (choice of choices(); track choice.value) {
      <button
        type="button"
        class="flex min-h-9 w-full cursor-pointer items-center gap-3 rounded-control border-0
          bg-transparent px-3 py-1 text-left text-control text-text hover:bg-surface"
        [attr.role]="several() ? 'checkbox' : 'radio'"
        [attr.aria-checked]="isChosen(choice.value)"
        (click)="choose(choice.value)"
        (keydown)="move($event)"
        data-choice
      >
        @if (several()) {
          <span
            class="inline-flex size-4.5 shrink-0 items-center justify-center rounded-tick border-2"
            [class]="isChosen(choice.value) ? 'border-accent bg-accent text-bg' : 'border-edge'"
            aria-hidden="true"
          >
            @if (isChosen(choice.value)) {
              <app-icon name="check" [size]="12" />
            }
          </span>
        }

        <span class="min-w-0 flex-1">{{ choice.label }}</span>

        @if (!several() && isChosen(choice.value)) {
          <app-icon class="text-accent" name="check" [size]="16" />
        }
      </button>
    }

    @if (several()) {
      <button
        type="button"
        class="mt-1 min-h-9 w-full cursor-pointer border-0 border-t border-line bg-transparent px-3
          text-left text-control text-text aria-disabled:cursor-default
          aria-disabled:text-text/60"
        [attr.aria-disabled]="chosen().length === 0"
        (click)="chosenChange.emit([])"
        (keydown)="move($event)"
        data-choice
      >
        Clear
      </button>
    }
  `,
  host: {
    class: 'flex flex-col',
    '[attr.role]': 'several() ? null : "radiogroup"',
    '[attr.aria-label]': 'several() ? null : label()',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class MenuChoices {
  readonly choices = input.required<readonly MenuChoice[]>();

  readonly chosen = input<readonly string[]>([]);

  readonly several = input(false);

  /** Names the group of choices of which one is chosen. */
  readonly label = input('');

  readonly chosenChange = output<string[]>();

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  constructor() {
    afterNextRender(() => {
      const first =
        this.host.querySelector<HTMLElement>('[aria-checked="true"]') ??
        this.host.querySelector<HTMLElement>('[data-choice]');

      first?.focus();
    });
  }

  protected isChosen(value: string): boolean {
    return this.chosen().includes(value);
  }

  protected choose(value: string): void {
    if (!this.several()) {
      this.chosenChange.emit([value]);

      return;
    }

    const chosen = this.isChosen(value)
      ? this.chosen().filter((each) => each !== value)
      : [...this.chosen(), value];

    // The order of the menu, so that the same ticks give the same address.
    this.chosenChange.emit(
      this.choices()
        .map((choice) => choice.value)
        .filter((each) => chosen.includes(each)),
    );
  }

  protected move(event: KeyboardEvent): void {
    const rows = [...this.host.querySelectorAll<HTMLElement>('[data-choice]')];
    const at = rows.indexOf(event.target as HTMLElement);
    const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: rows.length - 1 }[event.key];

    if (to !== undefined) {
      event.preventDefault();
      rows[(to + rows.length) % rows.length].focus();
    }
  }
}
