import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  inject,
  input,
  output,
} from '@angular/core';

import { keepFocusIn } from '../../core/keyboard/focus';
import { Button } from './button';
import { Icon } from './icon';

/**
 * A part of a page that couldn't be loaded or looked up: a grey triangle and normal words, never
 * red, because nothing of the owner went wrong.
 */
@Component({
  selector: 'app-part-failed-line',
  imports: [Button, Icon],
  template: `
    <span class="flex min-w-0 flex-1 basis-52 gap-2" role="status">
      <app-icon class="text-muted" name="alert" [size]="18" />

      <span>{{ text() }}</span>
    </span>

    <button appButton type="button" size="small" (click)="press()">
      <app-icon name="refresh" [size]="18" />
      Try again
    </button>
  `,
  host: { class: 'flex flex-wrap items-center gap-x-3 gap-y-2 text-control font-normal' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class PartFailedLine {
  readonly text = input.required<string>();

  readonly tryAgain = output<void>();

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  protected press(): void {
    // The line leaves while it tries again; what holds it stays.
    keepFocusIn(this.host.parentElement);
    this.tryAgain.emit();
  }
}
