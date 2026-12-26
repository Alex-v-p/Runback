import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  input,
  output,
} from '@angular/core';

import { formatCount } from '../../core/format/numbers';
import { keepFocusIn } from '../../core/keyboard/focus';
import { Button } from './button';
import { Icon } from './icon';

/** "4 new files." with Show them: the list itself never moves (rule 382). */
@Component({
  selector: 'app-new-items-line',
  imports: [Button, Icon],
  template: `
    @if (count() > 0) {
      <div class="flex flex-wrap items-center gap-3 rounded-panel bg-accentsoft py-2 pl-4 pr-2">
        <app-icon class="text-accent" name="info" [size]="18" />

        <span class="min-w-0 flex-1" role="status">{{ words() }}</span>

        <button appButton type="button" size="small" (click)="show()">Show them</button>
      </div>
    }
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class NewItemsLine {
  readonly count = input.required<number>();

  /** What is counted, for example "file" or "recording". */
  readonly one = input('file');

  readonly many = input<string>();

  /** Words for more than 99, where a board has them, such as "Many new entries." */
  readonly overNinetyNine = input('');

  readonly shown = output<void>();

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  protected readonly words = computed(() => {
    if (this.count() > 99 && this.overNinetyNine()) {
      return this.overNinetyNine();
    }

    const word = this.count() === 1 ? this.one() : (this.many() ?? `${this.one()}s`);

    return `${formatCount(this.count())} new ${word}.`;
  });

  protected show(): void {
    // The line leaves once its items are in the list.
    keepFocusIn(this.host.parentElement);
    this.shown.emit();
  }
}
