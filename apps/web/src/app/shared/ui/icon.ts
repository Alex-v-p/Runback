import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { ICON_PATHS, IconName } from './icon-paths';

/** A sign beside words. It is never read out: the control or the words name it. */
@Component({
  selector: 'app-icon',
  template: `
    @if (name() === 'play') {
      <svg [attr.width]="size()" [attr.height]="size()" viewBox="0 0 16 16" aria-hidden="true">
        <path d="M4 2.2v11.6L13.5 8z" fill="currentColor" />
      </svg>
    } @else if (name() === 'runback') {
      <svg [attr.width]="size()" [attr.height]="size()" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M11 6 3 12l8 6ZM21 6l-8 6 8 6Z" fill="currentColor" />
      </svg>
    } @else {
      <svg
        [attr.width]="size()"
        [attr.height]="size()"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="1.75"
        stroke-linecap="round"
        stroke-linejoin="round"
        aria-hidden="true"
      >
        <path [attr.d]="path()" />
      </svg>
    }
  `,
  host: { class: 'inline-flex shrink-0' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Icon {
  readonly name = input.required<IconName>();

  /** In px at 100 percent, as on the boards. */
  readonly size = input(20);

  protected readonly path = computed(() => {
    const name = this.name();

    return name === 'play' || name === 'runback' ? '' : ICON_PATHS[name];
  });
}
