/**
 * One filter chip with what opens under it. A chip that is on is blue, reads its choice and has a
 * cross that takes only that choice off.
 */

import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  inject,
  input,
  model,
  output,
  signal,
  viewChild,
} from '@angular/core';

import { Icon } from '../../../../shared/ui/icon';

/** The widest a menu gets, `max-w-80`, in root font sizes. */
const MENU_WIDTH_REM = 20;

@Component({
  selector: 'app-filter-menu',
  imports: [Icon],
  template: `
    <span
      class="inline-flex min-h-9 items-center rounded-full border"
      [class]="on() ? 'border-accent bg-accentsoft text-accent' : 'border-edge text-text'"
    >
      <button
        #trigger
        data-chip
        type="button"
        class="inline-flex min-h-8.5 max-w-full cursor-pointer items-center gap-1.5 rounded-full
          border-0 bg-transparent py-1 pl-3.5 text-left text-control"
        [class]="on() ? 'pr-1' : 'pr-3.5'"
        aria-haspopup="dialog"
        [attr.aria-expanded]="open()"
        (click)="toggle()"
        (keydown.delete)="takeOff($event)"
      >
        {{ words() }}

        @if (!on()) {
          <app-icon name="down" [size]="14" />
        }
      </button>

      @if (on()) {
        <button
          type="button"
          class="inline-flex size-8 cursor-pointer items-center justify-center rounded-full border-0
            bg-transparent"
          [attr.aria-label]="'Remove filter: ' + words()"
          (click)="takeOff($event)"
        >
          <app-icon name="x" [size]="14" />
        </button>
      }
    </span>

    @if (open()) {
      <!-- Catches the click beside it. -->
      <div class="fixed inset-0 z-20" (click)="close()" aria-hidden="true"></div>

      <div
        [class]="opensLeftwards() ? 'right-0' : 'left-0'"
        class="absolute top-full z-30 mt-2 flex max-h-[70vh] w-max min-w-52 max-w-80 flex-col
          overflow-y-auto rounded-panel border border-line bg-raised p-2 text-text shadow-overlay"
        role="dialog"
        [attr.aria-label]="name()"
        (keydown.escape)="close($event)"
        (focusout)="onFocusOut($event)"
      >
        <ng-content />
      </div>
    }
  `,
  host: { class: 'relative inline-flex max-w-full' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FilterMenu {
  /** What the filter is, such as "Any time". */
  readonly name = input.required<string>();

  /** The choice; without one the chip reads its name. */
  readonly choice = input('');

  readonly open = model(false);

  readonly removed = output<void>();

  private readonly trigger = viewChild.required<ElementRef<HTMLButtonElement>>('trigger');

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  /** Without room to the right of its chip, the menu ends where the chip ends. */
  protected readonly opensLeftwards = signal(false);

  private readonly injector = inject(Injector);

  protected toggle(): void {
    const view = this.host.ownerDocument.defaultView;

    if (view && !this.open()) {
      const root = this.host.ownerDocument.documentElement;
      const width = MENU_WIDTH_REM * parseFloat(view.getComputedStyle(root).fontSize || '16');

      this.opensLeftwards.set(this.host.getBoundingClientRect().left + width > root.clientWidth);
    }

    this.open.set(!this.open());

    if (this.open()) {
      afterNextRender(() => this.focusFirst(), { injector: this.injector });
    }
  }

  /**
   * The chosen row, else the field or the first row. From here: what stands in the menu is made
   * with the page, long before the menu opens.
   */
  private focusFirst(): void {
    const panel = this.host.querySelector('[role="dialog"]');
    const first =
      panel?.querySelector<HTMLElement>('[aria-checked="true"]') ??
      panel?.querySelector<HTMLElement>('input, [data-choice]');

    first?.focus();
  }

  protected on(): boolean {
    return this.choice() !== '';
  }

  protected words(): string {
    return this.choice() || this.name();
  }

  /** Closes and gives the focus back to the chip. */
  close(event?: Event): void {
    event?.preventDefault();
    this.open.set(false);
    this.trigger().nativeElement.focus();
  }

  protected takeOff(event: Event): void {
    if (!this.on()) {
      return;
    }

    event.preventDefault();
    this.open.set(false);
    // The cross leaves with the choice.
    this.trigger().nativeElement.focus();
    this.removed.emit();
  }

  /** Tab out of the menu closes it. */
  protected onFocusOut(event: FocusEvent): void {
    const panel = event.currentTarget as HTMLElement;

    if (event.relatedTarget instanceof Node && !panel.contains(event.relatedTarget)) {
      this.open.set(false);
    }
  }
}
