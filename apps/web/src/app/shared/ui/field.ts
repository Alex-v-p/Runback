import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  afterNextRender,
  afterRenderEffect,
  computed,
  inject,
  input,
  model,
  signal,
  untracked,
  viewChild,
} from '@angular/core';

import { ERROR_TEXT } from '../../core/format/errors';
import { formatCount } from '../../core/format/numbers';
import { Icon } from './icon';
import { nextId } from './ids';

/** `name` and `note` have a longest length; more gives S-13 and nothing typed is cut off. */
export type FieldLimit = 'name' | 'note' | 'none';

const LIMITS: Readonly<Record<'name' | 'note', number>> = {
  name: 200,
  note: 10_000,
};

/**
 * A text field of one or several lines with its label, help and error. The form sets `error` after
 * its main button and calls `focus()` on the first wrong field (rule 169).
 */
@Component({
  selector: 'app-field',
  imports: [Icon],
  template: `
    <label class="text-body font-semibold" [class.sr-only]="hideLabel()" [for]="id">
      {{ label() }}
    </label>

    <span class="relative block">
      @if (lines() > 1) {
        <textarea
          #control
          [id]="id"
          [class]="controlClasses()"
          [rows]="lines()"
          [value]="value()"
          [placeholder]="placeholder()"
          [attr.aria-invalid]="shownError() ? 'true' : null"
          [attr.aria-describedby]="describedBy()"
          (input)="typed($event)"
        ></textarea>
      } @else {
        <input
          #control
          [id]="id"
          [class]="controlClasses()"
          [type]="inputType()"
          [value]="value()"
          [placeholder]="placeholder()"
          [attr.autocomplete]="autocomplete() || null"
          [attr.aria-invalid]="shownError() ? 'true' : null"
          [attr.aria-describedby]="describedBy()"
          (input)="typed($event)"
        />
      }

      @if (type() === 'password') {
        <button
          type="button"
          class="absolute right-0 top-0 inline-flex size-11 cursor-pointer items-center
            justify-center rounded-control border-0 bg-transparent text-muted"
          aria-label="Show the password"
          [attr.aria-pressed]="revealed()"
          (click)="revealed.set(!revealed())"
        >
          <app-icon class="mx-auto" name="eye" />
        </button>
      }
    </span>

    @if (shownError()) {
      <span
        class="flex items-start gap-1.5 text-small text-danger"
        [attr.role]="tooLong() ? null : 'alert'"
        [id]="id + '-text'"
      >
        <app-icon name="alert" [size]="15" />

        <span>{{ shownError() }}</span>
      </span>
    } @else if (help()) {
      <span class="text-small text-muted" [id]="id + '-text'">{{ help() }}</span>
    }

    <span class="sr-only" role="alert">{{ limitPassed() }}</span>
  `,
  host: { class: 'flex w-full flex-col gap-1.5' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Field {
  readonly label = input.required<string>();

  readonly value = model('');

  readonly help = input('');

  readonly error = input('');

  readonly placeholder = input('');

  readonly type = input<'text' | 'password'>('text');

  readonly autocomplete = input('');

  readonly lines = input(1);

  readonly limit = input<FieldLimit>('none');

  /** The label is still the name of the field, only not seen. */
  readonly hideLabel = input(false);

  /** In pixels: a field of several lines grows with its text up to this height, then scrolls. */
  readonly growTo = input<number | null>(null);

  private readonly control = viewChild.required<ElementRef<HTMLElement>>('control');

  protected readonly id = nextId('field');

  protected readonly revealed = signal(false);

  protected readonly inputType = computed(() => (this.revealed() ? 'text' : this.type()));

  private readonly length = computed(() => Array.from(this.value()).length);

  protected readonly tooLong = computed(() => {
    const limit = this.limit();

    return limit !== 'none' && this.length() > LIMITS[limit];
  });

  /** S-13 while the text is too long, else what the form says. */
  readonly shownError = computed(() => {
    if (!this.tooLong()) {
      return this.error();
    }

    const words = this.limit() === 'name' ? ERROR_TEXT.nameTooLong : ERROR_TEXT.noteTooLong;

    return words(formatCount(this.length()));
  });

  /** Read out once, when the limit is passed: the number that follows would interrupt each key. */
  protected readonly limitPassed = computed(() =>
    this.tooLong() ? untracked(this.shownError) : '',
  );

  protected readonly describedBy = computed(() =>
    this.shownError() || this.help() ? `${this.id}-text` : null,
  );

  protected readonly controlClasses = computed(() => {
    const border = this.shownError() ? 'border-danger' : 'border-edge';
    const room = this.type() === 'password' ? 'pr-12' : 'pr-3';

    return `block min-h-11 w-full rounded-control border bg-surface py-2.5 pl-3 ${room} text-body text-text placeholder:text-subtle ${border}`;
  });

  constructor() {
    // Once for every change of the text: the height is read and set, and nothing depends on it.
    afterRenderEffect(() => {
      this.value();

      const limit = this.growTo();

      if (limit !== null && this.lines() > 1) {
        this.fitHeight(limit);
      }
    });

    const destroyRef = inject(DestroyRef);

    afterNextRender(() => {
      const element = this.control().nativeElement;
      const view = element.ownerDocument.defaultView;

      if (this.growTo() === null || this.lines() === 1 || !view?.ResizeObserver) {
        return;
      }

      // Narrower, for example when a phone is turned, the same text needs more lines.
      let width = element.offsetWidth;
      const observer = new view.ResizeObserver(() => {
        const limit = this.growTo();

        if (limit !== null && element.offsetWidth !== width) {
          width = element.offsetWidth;
          this.fitHeight(limit);
        }
      });

      observer.observe(element);
      destroyRef.onDestroy(() => observer.disconnect());
    });
  }

  focus(): void {
    this.control().nativeElement.focus();
  }

  protected typed(event: Event): void {
    this.value.set((event.target as HTMLInputElement | HTMLTextAreaElement).value);
  }

  private fitHeight(limit: number): void {
    const element = this.control().nativeElement;
    const wrapper = element.parentElement;

    // Holds the height of the page meanwhile: a shorter one would move what is scrolled to.
    if (wrapper) {
      wrapper.style.height = `${wrapper.offsetHeight}px`;
    }

    // Back to its lines first, so that it also gets smaller.
    element.style.height = 'auto';

    const borders = element.offsetHeight - element.clientHeight;

    element.style.height = `${Math.min(element.scrollHeight + borders, limit)}px`;

    if (wrapper) {
      wrapper.style.height = '';
    }
  }
}
