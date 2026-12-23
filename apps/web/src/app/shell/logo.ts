import { ChangeDetectionStrategy, Component } from '@angular/core';

/** The two triangles of the mark; the name stands beside them or is said by the link around. */
@Component({
  selector: 'app-logo',
  template: `
    <svg width="20" height="14" viewBox="0 0 20 14" aria-hidden="true">
      <path d="M10 1v12L1 7z" fill="currentColor" />
      <path class="text-accent" d="M19 1v12l-9-6z" fill="currentColor" />
    </svg>
  `,
  host: { class: 'inline-flex shrink-0' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Logo {}
