import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  input,
  model,
  output,
  linkedSignal,
  signal,
  viewChild,
} from '@angular/core';

import { WindowSize } from '../../core/navigation/window-size';
import { Icon } from '../ui/icon';
import { nextId } from '../ui/ids';
import { spokenError } from './spoken-error';

export type PasswordKind = 'current-password' | 'new-password';

/**
 * A password with its Show button, in every state of board A1. The value only ever lives in the
 * property of the input, never in an attribute. It hides again when the page is left.
 */
@Component({
  selector: 'app-password-field',
  imports: [Icon],
  template: `
    <label class="text-body font-semibold" [for]="id">{{ label() }}</label>

    <span class="relative block">
      <input
        #control
        [id]="id"
        [class]="controlClasses()"
        [type]="revealed() ? 'text' : 'password'"
        [name]="autocomplete()"
        [attr.autocomplete]="autocomplete()"
        autocapitalize="off"
        autocorrect="off"
        spellcheck="false"
        [value]="value()"
        [readOnly]="waiting()"
        [attr.aria-invalid]="error() ? 'true' : null"
        [attr.aria-describedby]="note() ? id + '-note' : null"
        (input)="typed($event)"
        (keydown)="watchCapsLock($event)"
        (keyup)="watchCapsLock($event)"
      />

      <!-- A mouse press must not take the cursor out of the field. -->
      <button
        type="button"
        class="absolute right-0 top-0 inline-flex size-11 cursor-pointer items-center
          justify-center rounded-control border-0 bg-transparent"
        [class]="waiting() ? 'text-text/60' : 'text-muted'"
        [attr.aria-label]="(revealed() ? 'Hide ' : 'Show ') + spoken()"
        (mousedown)="$event.preventDefault()"
        (click)="revealed.set(!revealed())"
      >
        <app-icon [name]="revealed() ? 'eye-off' : 'eye'" />
      </button>
    </span>

    @if (error()) {
      <span class="flex items-start gap-1.5 text-small text-danger" [id]="id + '-note'">
        <app-icon name="alert" [size]="15" />

        <span>{{ error() }}</span>
      </span>
    } @else if (note()) {
      <span class="text-small text-muted" [id]="id + '-note'">{{ note() }}</span>
    }

    <span class="sr-only" role="alert">{{ said() }}</span>
  `,
  host: {
    class: 'flex w-full flex-col gap-1.5',
    '(focusout)': 'focusMoved($event)',
    '(document:submit)': 'hideAtSubmit($event)',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class PasswordField {
  readonly label = input.required<string>();

  /** What the Show button names, such as "the new password". */
  readonly spoken = input.required<string>();

  /** What a password manager goes by. */
  readonly autocomplete = input.required<PasswordKind>();

  readonly value = model('');

  readonly help = input('');

  readonly error = input('');

  protected readonly said = spokenError(this.error);

  /** Being sent, or tries are paused: grey and not to be changed, with the text kept. */
  readonly waiting = input(false);

  /** The cursor went out of the field and its button. */
  readonly left = output<void>();

  private readonly control = viewChild.required<ElementRef<HTMLInputElement>>('control');

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  private readonly windowSize = inject(WindowSize);

  protected readonly id = nextId('password');

  /** Hidden again as soon as the form is being sent. */
  protected readonly revealed = linkedSignal<boolean, boolean>({
    source: this.waiting,
    computation: (waiting, previous) => !waiting && (previous?.value ?? false),
  });

  private readonly capsLock = signal(false);

  /** The line under the field; an error takes its place. */
  protected readonly note = computed(() => {
    if (this.error()) {
      return this.error();
    }

    return this.capsLock() && !this.windowSize.phone() ? 'Caps Lock is on.' : this.help();
  });

  protected readonly controlClasses = computed(() => {
    const border = this.error() ? 'border-danger' : 'border-edge';
    const ground = this.waiting() ? 'bg-transparent text-text/60' : 'bg-surface text-text';

    return `block min-h-11 w-full rounded-control border py-2.5 pl-3 pr-12 text-body ${ground} ${border}`;
  });

  focus(): void {
    this.control().nativeElement.focus();
  }

  /** After a wrong password, so that typing replaces it. */
  select(): void {
    this.focus();
    this.control().nativeElement.select();
  }

  /** At the press of the button, also when a field is wrong and nothing is sent. */
  protected hideAtSubmit(event: Event): void {
    if ((event.target as Node).contains(this.host)) {
      this.revealed.set(false);
    }
  }

  protected typed(event: Event): void {
    this.value.set((event.target as HTMLInputElement).value);
  }

  protected watchCapsLock(event: KeyboardEvent): void {
    // Some password managers send key events that can't tell.
    this.capsLock.set(event.getModifierState?.('CapsLock') ?? false);
  }

  protected focusMoved(event: FocusEvent): void {
    if (this.host.contains(event.relatedTarget as Node | null)) {
      return;
    }

    this.capsLock.set(false);
    this.left.emit();
  }
}
