import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  computed,
  inject,
  input,
} from '@angular/core';

import { nextId } from './ids';
import { SAY_REASON } from './tap-reason';

/** `danger` is only for a button that deletes something. */
export type ButtonKind = 'primary' | 'secondary' | 'quiet' | 'danger';

/** `main`: main and dialog buttons. `small`: in a message, a line or a row. */
export type ButtonSize = 'main' | 'dialog' | 'small';

const BASE =
  'inline-flex max-w-full items-center justify-center gap-2 rounded-control border py-1 ' +
  'text-center no-underline';

const SIZES: Readonly<Record<ButtonSize, string>> = {
  main: 'min-h-10 px-4 text-action phone:min-h-11',
  dialog: 'min-h-10 px-4 text-action phone:min-h-12 phone:w-full',
  small: 'min-h-9 px-3 text-control font-semibold phone:min-h-11',
};

const KINDS: Readonly<Record<ButtonKind, string>> = {
  primary: 'cursor-pointer border-primary bg-primary text-onprimary',
  secondary: 'cursor-pointer border-edge bg-transparent text-text',
  quiet: 'cursor-pointer border-transparent bg-transparent text-text',
  danger: 'cursor-pointer border-danger bg-danger text-bg',
};

// The same look for "can't be used yet" and "at work", also for a main button (S10).
// Faded colours and no opacity, which would fade the hint with the reason too.
const GREYED = 'cursor-default border-edge/60 bg-transparent text-text/60';

const HINT =
  'pointer-events-none absolute bottom-full left-0 z-30 mb-2 hidden w-max max-w-64 rounded-control ' +
  'border border-edge bg-raised px-3 py-1.5 text-left text-small text-text ' +
  'group-focus-visible/button:block';

/**
 * Every button. A greyed one stays reachable with Tab, says its reason and does nothing; a busy one
 * reads what it is doing instead of its name.
 */
@Component({
  selector: 'button[appButton], a[appButton]',
  template: `
    @if (busy()) {
      <span>{{ busy() }}</span>
    } @else {
      <ng-content />
    }

    @if (reason()) {
      <span class="sr-only" [id]="reasonId">{{ reason() }}</span>

      <span [class]="hintClasses" aria-hidden="true">{{ reason() }}</span>
    }
  `,
  host: {
    '[class]': 'classes()',
    '[attr.aria-disabled]': 'isOff() ? "true" : null',
    '[attr.aria-busy]': 'busy() ? "true" : null',
    '[attr.aria-describedby]': 'reason() ? reasonId : null',
    '[attr.title]': 'reason() || hint() || null',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Button {
  readonly kind = input<ButtonKind | ''>('secondary', { alias: 'appButton' });

  readonly size = input<ButtonSize>('main');

  /** Why it can't be used now; empty when it can. */
  readonly reason = input('', { alias: 'blocked' });

  /** Greyed where the boards give no words for why, such as Save before anything differs. */
  readonly off = input(false);

  /** "Saving…", "Trying…" or "Checking…" while it is at work. */
  readonly busy = input('');

  /** A hint on resting, such as "Undo (Ctrl Z)". */
  readonly hint = input('');

  protected readonly reasonId = nextId('reason');

  protected readonly hintClasses = HINT;

  protected readonly isOff = computed(() => this.off() || !!this.reason() || !!this.busy());

  protected readonly classes = computed(() => {
    // An empty `appButton` is the ordinary one.
    const kind = this.kind() || 'secondary';

    // What the hint stands on. Only then, so a caller can place other buttons itself.
    const anchor = this.reason() ? 'group/button relative' : '';

    return `${BASE} ${SIZES[this.size()]} ${this.isOff() ? GREYED : KINDS[kind]} ${anchor}`;
  });

  constructor() {
    const element = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
    const sayReason = inject(SAY_REASON);

    // In the capture phase, so no handler of the page runs and no form is sent.
    const swallow = (event: Event) => {
      if (!this.isOff()) {
        return;
      }

      event.preventDefault();
      event.stopImmediatePropagation();

      // A mouse has the hint on resting. A finger, a pen and Enter get the message.
      const byMouse = (event as PointerEvent).pointerType === 'mouse';

      if (this.reason() && !byMouse) {
        sayReason(this.reason());
      }
    };

    element.addEventListener('click', swallow, { capture: true });

    inject(DestroyRef).onDestroy(() =>
      element.removeEventListener('click', swallow, { capture: true }),
    );
  }
}
