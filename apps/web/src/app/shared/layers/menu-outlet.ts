import { ChangeDetectionStrategy, Component, DestroyRef, inject } from '@angular/core';

import { Menu } from './menu';
import { Menus } from './menus';

/** Where the open menu is drawn. Dialogs have their own, above the page's. */
@Component({
  selector: 'app-menu-outlet',
  imports: [Menu],
  template: `
    @if (menus.topOutlet() === this) {
      @if (menus.current(); as menu) {
        @for (each of [menu]; track each) {
          <app-menu [menu]="each" (chosen)="menus.close($event)" />
        }
      }
    }
  `,
  host: { class: 'contents' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class MenuOutlet {
  protected readonly menus = inject(Menus);

  constructor() {
    inject(DestroyRef).onDestroy(this.menus.addOutlet(this));
  }
}
