import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  input,
  model,
} from '@angular/core';

import { Icon } from './icon';

export interface ChoiceRow {
  value: string;
  title: string;
  line?: string;
  /** It can't be chosen now; `line` says why and stays readable. */
  unavailable?: boolean;
}

/**
 * Rows to choose from: one of several, or with `several` some of a list. A row that can't be chosen
 * stays, with its name dimmed.
 */
@Component({
  selector: 'app-choice-rows',
  imports: [Icon],
  template: `
    @for (row of rows(); track row.value) {
      <button
        type="button"
        class="flex min-h-12 w-full items-center gap-3 rounded-field border px-3 py-2 text-left
          text-text phone:min-h-14"
        [class]="rowClasses(row)"
        [attr.role]="several() ? 'checkbox' : 'radio'"
        [attr.aria-checked]="isChosen(row)"
        [attr.aria-disabled]="row.unavailable ? 'true' : null"
        [attr.tabindex]="several() || row.value === tabStop() ? 0 : -1"
        [attr.data-value]="row.value"
        (click)="choose(row)"
        (keydown)="move($event, row)"
      >
        <span
          class="inline-flex size-5 shrink-0 items-center justify-center border-2"
          [class]="markClasses(row)"
          aria-hidden="true"
        >
          @if (isChosen(row)) {
            @if (several()) {
              <app-icon name="check" [size]="14" />
            } @else {
              <span class="size-2 rounded-full bg-bg"></span>
            }
          }
        </span>

        <span class="min-w-0 flex-1">
          <span class="block text-action" [class.text-muted]="row.unavailable">{{
            row.title
          }}</span>

          @if (row.line) {
            <span class="block text-small text-muted">{{ row.line }}</span>
          }
        </span>
      </button>
    }
  `,
  host: {
    class: 'flex flex-col gap-1',
    '[attr.role]': 'several() ? "group" : "radiogroup"',
    '[attr.aria-label]': 'label()',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ChoiceRows {
  readonly rows = input.required<ChoiceRow[]>();

  readonly label = input.required<string>();

  readonly several = input(false);

  /** The chosen values; one at most without `several`. */
  readonly chosen = model<string[]>([]);

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  private readonly usable = computed(() => this.rows().filter((row) => !row.unavailable));

  /** One of several is one Tab stop: the chosen row, else the first. */
  protected readonly tabStop = computed(() => {
    const chosen = this.rows().find((row) => row.value === this.chosen()[0]);

    return (chosen ?? this.usable()[0] ?? this.rows()[0])?.value;
  });

  protected isChosen(row: ChoiceRow): boolean {
    return this.chosen().includes(row.value);
  }

  protected rowClasses(row: ChoiceRow): string {
    if (row.unavailable) {
      return 'cursor-default border-line bg-transparent';
    }

    return this.isChosen(row)
      ? 'cursor-pointer border-accent bg-accentsoft'
      : 'cursor-pointer border-edge bg-transparent';
  }

  protected markClasses(row: ChoiceRow): string {
    const shape = this.several() ? 'rounded-tick' : 'rounded-full';

    if (row.unavailable) {
      return `${shape} border-line`;
    }

    return this.isChosen(row) ? `${shape} border-accent bg-accent text-bg` : `${shape} border-edge`;
  }

  protected choose(row: ChoiceRow): void {
    if (row.unavailable) {
      return;
    }

    if (!this.several()) {
      this.chosen.set([row.value]);

      return;
    }

    this.chosen.update((chosen) =>
      chosen.includes(row.value)
        ? chosen.filter((value) => value !== row.value)
        : [...chosen, row.value],
    );
  }

  /** Arrows move between the radios and choose, as radio buttons do. */
  protected move(event: KeyboardEvent, from: ChoiceRow): void {
    const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[event.key];

    if (this.several() || !step) {
      return;
    }

    event.preventDefault();

    const usable = this.usable();
    const index = usable.findIndex((row) => row.value === from.value);
    const next = usable[(index + step + usable.length) % usable.length];

    if (next) {
      this.choose(next);
      const rows = this.host.querySelectorAll<HTMLElement>('[data-value]');

      [...rows].find((row) => row.dataset['value'] === next.value)?.focus();
    }
  }
}
