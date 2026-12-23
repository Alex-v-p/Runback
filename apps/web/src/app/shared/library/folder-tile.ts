import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { Address } from '../../core/addresses/addresses';
import { STATES, StateKey } from '../../core/availability/states';
import { MenuFor } from '../layers/menu-for';
import type { MenuItem } from '../layers/menus';
import { Icon } from '../ui/icon';
import { StateLabel } from '../ui/state-label';
import { SIGN_ICONS } from '../ui/state-look';
import { folderPictureLook } from './folder-picture';

/** A year or folder: its picture, its name, one line and below them the label of its state. */
@Component({
  selector: 'app-folder-tile',
  imports: [Icon, MenuFor, RouterLink, StateLabel],
  template: `
    <article [appMenuFor]="menu()" [menuTitle]="name()" (menuChosen)="menuChosen.emit($event)">
      <a
        class="flex flex-col gap-2.5 rounded-control text-text no-underline"
        data-roving
        [routerLink]="link().commands"
        [queryParams]="link().queryParams"
      >
        <span
          class="relative flex aspect-video items-center justify-center overflow-hidden rounded-control
            text-muted"
          [class]="look() === 'sign' ? 'border border-dashed border-edge' : 'bg-side'"
        >
          @if (look() === 'sign') {
            <app-icon [name]="sign()" [size]="24" />
          } @else {
            <img
              class="absolute inset-0 size-full object-cover"
              alt=""
              loading="lazy"
              [src]="src()"
            />

            @if (look() === 'dimmed') {
              <span class="absolute inset-0 bg-dim"></span>
            }
          }
        </span>

        <span class="flex flex-col items-start gap-0.5">
          <span class="text-body font-semibold wrap-anywhere">{{ name() }}</span>

          @if (line()) {
            <span class="text-small text-muted">{{ line() }}</span>
          }

          @if (state(); as state) {
            <app-state-label [state]="state" />
          }
        </span>
      </a>
    </article>
  `,
  host: { class: 'block min-w-0' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FolderTile {
  readonly name = input.required<string>();

  readonly line = input('');

  readonly src = input('');

  readonly state = input<StateKey | null>(null);

  readonly link = input.required<Address>();

  readonly menu = input<MenuItem[]>([]);

  readonly menuChosen = output<string>();

  protected readonly look = computed(() => folderPictureLook(this.state(), !!this.src()));

  protected readonly sign = computed(() => {
    const state = this.state();

    return state ? SIGN_ICONS[STATES[state].sign] : 'folder';
  });
}
