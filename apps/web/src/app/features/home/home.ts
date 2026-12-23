import { ChangeDetectionStrategy, Component } from '@angular/core';

/** Placeholder start page until the library screens exist. */
@Component({
  selector: 'app-home',
  template: `
    <h2 class="text-xl font-semibold">Library</h2>

    <p class="mt-2 text-text-muted">There is nothing to show yet.</p>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Home {}
