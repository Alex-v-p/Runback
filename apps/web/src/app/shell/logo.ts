import { ChangeDetectionStrategy, Component, input } from '@angular/core';

/** The two triangles of the mark; the name stands beside them or is said by the link around. */
@Component({
  selector: 'app-logo',
  template: `
    <svg [attr.width]="size()" [attr.height]="size()" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M11 5v14L2 12z" fill="currentColor" />
      <path class="text-accent" d="M20 5v14l-9-7z" fill="currentColor" />
    </svg>
  `,
  host: { class: 'inline-flex shrink-0' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Logo {
  readonly size = input(24);
}
