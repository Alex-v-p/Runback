import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  input,
  model,
  viewChild,
} from '@angular/core';

import { Icon } from '../ui/icon';
import { nextId } from '../ui/ids';
import { groupResetCode, resetCodeCharacters } from './password-rules';
import { spokenError } from './spoken-error';

/** `setup`: the code of the server's settings, exactly. `reset`: 16 signs in four groups. */
export type CodeKind = 'setup' | 'reset';

/** A code to compare with what the server says, so it is always readable. */
@Component({
  selector: 'app-code-field',
  imports: [Icon],
  template: `
    <label class="text-body font-semibold" [for]="id">{{ label() }}</label>

    <input
      #control
      type="text"
      [id]="id"
      [class]="controlClasses()"
      [name]="kind() + '-code'"
      autocomplete="off"
      [attr.autocapitalize]="kind() === 'reset' ? 'characters' : 'none'"
      autocorrect="off"
      spellcheck="false"
      [value]="value()"
      [readOnly]="waiting()"
      [attr.aria-invalid]="error() ? 'true' : null"
      [attr.aria-describedby]="error() || help() ? id + '-note' : null"
      (input)="typed($event)"
    />

    @if (error()) {
      <span class="flex items-start gap-1.5 text-small text-danger" [id]="id + '-note'">
        <app-icon name="alert" [size]="15" />

        <span>{{ error() }}</span>
      </span>
    } @else if (help()) {
      <span class="text-small text-muted" [id]="id + '-note'">{{ help() }}</span>
    }

    <span class="sr-only" role="alert">{{ said() }}</span>
  `,
  host: { class: 'flex w-full flex-col gap-1.5' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class CodeField {
  readonly label = input.required<string>();

  readonly kind = input.required<CodeKind>();

  readonly value = model('');

  readonly help = input('');

  readonly error = input('');

  protected readonly said = spokenError(this.error);

  readonly waiting = input(false);

  private readonly control = viewChild.required<ElementRef<HTMLInputElement>>('control');

  protected readonly id = nextId('code');

  protected readonly controlClasses = computed(() => {
    const border = this.error() ? 'border-danger' : 'border-edge';
    const ground = this.waiting() ? 'bg-transparent text-text/60' : 'bg-surface text-text';

    return `block min-h-11 w-full rounded-control border px-3 py-2.5 text-body font-semibold tracking-wide ${ground} ${border}`;
  });

  focus(): void {
    this.control().nativeElement.focus();
  }

  protected typed(event: Event): void {
    const element = event.target as HTMLInputElement;

    if (this.kind() === 'reset') {
      regroup(element);
    }

    this.value.set(element.value);
  }
}

/** Groups what is typed and keeps the cursor behind the same sign. */
function regroup(element: HTMLInputElement): void {
  const cursor = element.selectionStart ?? element.value.length;
  const signsBefore = resetCodeCharacters(element.value.slice(0, cursor)).length;

  element.value = groupResetCode(element.value);

  // One dash stands before every fourth sign after the first.
  const dashesBefore = Math.max(0, Math.floor((signsBefore - 1) / 4));

  element.setSelectionRange(signsBefore + dashesBefore, signsBefore + dashesBefore);
}
