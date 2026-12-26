import { Directive, ElementRef, inject, input, output } from '@angular/core';

import { MenuItem, Menus } from './menus';

/**
 * The menu of an item: right-click, the menu key, Shift F10 and holding a finger open it on the
 * element; its three dots call `open` with themselves.
 */
@Directive({
  selector: '[appMenuFor]',
  exportAs: 'appMenuFor',
  host: { '(contextmenu)': 'openAt($event)' },
})
export class MenuFor {
  readonly items = input.required<MenuItem[]>({ alias: 'appMenuFor' });

  readonly menuTitle = input.required<string>();

  readonly menuChosen = output<string>();

  private readonly menus = inject(Menus);

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  open(anchor: HTMLElement, point?: { x: number; y: number }): void {
    if (this.items().length === 0) {
      return;
    }

    void this.menus
      .open({ items: this.items(), title: this.menuTitle(), anchor, point })
      .then((chosen) => {
        if (chosen !== null) {
          this.menuChosen.emit(chosen);
        }
      });
  }

  protected openAt(event: MouseEvent): void {
    if (this.items().length === 0) {
      return;
    }

    event.preventDefault();

    const target = event.target instanceof HTMLElement ? event.target : this.host;
    const anchor = target.closest<HTMLElement>('a[href], button, [tabindex]') ?? this.host;

    // The keyboard gives no place.
    const fromPointer = event.clientX !== 0 || event.clientY !== 0;

    this.open(anchor, fromPointer ? { x: event.clientX, y: event.clientY } : undefined);
  }
}
