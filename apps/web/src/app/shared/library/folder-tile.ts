import {
  ChangeDetectionStrategy,
  Component,
  computed,
  input,
  output,
  viewChild,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { Address } from '../../core/addresses/addresses';
import { STATES, StateKey } from '../../core/availability/states';
import { MenuFor } from '../layers/menu-for';
import type { MenuItem } from '../layers/menus';
import { Icon } from '../ui/icon';
import { StateLabel } from '../ui/state-label';
import { SIGN_ICONS } from '../ui/state-look';
import { folderPictureLook } from './folder-picture';

/**
 * A year or folder: its picture, its name, one line and below them the label of its state. With a
 * menu it has three dots, as a phone may not open it by holding.
 */
@Component({
  selector: 'app-folder-tile',
  imports: [Icon, MenuFor, RouterLink, StateLabel],
  template: `
    <article
      class="group relative"
      [appMenuFor]="menu()"
      [menuTitle]="name()"
      (menuChosen)="menuChosen.emit($event)"
    >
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

        <span class="flex flex-col items-start gap-0.5" [class.pr-9]="menu().length > 0">
          <span class="flex max-w-full items-start gap-1.5">
            @if (folderSign()) {
              <app-icon class="pt-1 text-muted" name="folder" [size]="15" />
            }

            <span class="min-w-0 text-body font-semibold wrap-anywhere">{{ name() }}</span>
          </span>

          @if (line()) {
            <span class="text-small text-muted">{{ line() }}</span>
          }

          @if (state(); as state) {
            <app-state-label [state]="state" />
          }
        </span>
      </a>

      @if (menu().length > 0) {
        <button
          #dots
          type="button"
          class="absolute bottom-1 right-0 inline-flex size-8 cursor-pointer items-center justify-center
            rounded-control border-0 bg-transparent text-text desktop:opacity-0
            desktop:focus-visible:opacity-100 desktop:group-focus-within:opacity-100
            desktop:group-hover:opacity-100 phone:size-11"
          [attr.aria-label]="'More for ' + name()"
          aria-haspopup="menu"
          (click)="openMenu(dots)"
        >
          <app-icon name="more" />
        </button>
      }
    </article>
  `,
  host: { class: 'block min-w-0', '[attr.data-roving-item]': 'itemId()' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FolderTile {
  /** Tells Back which card to return to, also when two have the same link. */
  readonly itemId = input.required<string>();

  readonly name = input.required<string>();

  readonly line = input('');

  readonly src = input('');

  readonly state = input<StateKey | null>(null);

  readonly link = input.required<Address>();

  readonly menu = input<MenuItem[]>([]);

  /** A folder sign before the name, to tell a folder among files. */
  readonly folderSign = input(false);

  readonly menuChosen = output<string>();

  private readonly menuFor = viewChild.required(MenuFor);

  protected readonly look = computed(() => folderPictureLook(this.state(), !!this.src()));

  protected readonly sign = computed(() => {
    const state = this.state();

    return state ? SIGN_ICONS[STATES[state].sign] : 'folder';
  });

  protected openMenu(anchor: HTMLElement): void {
    this.menuFor().open(anchor);
  }
}
