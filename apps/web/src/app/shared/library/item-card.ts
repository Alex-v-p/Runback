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
import type { StateKey } from '../../core/availability/states';
import { MenuFor } from '../layers/menu-for';
import type { MenuItem } from '../layers/menus';
import { Icon } from '../ui/icon';
import { FileName } from './file-name';
import { FolderLine } from './folder-line';
import type { CardWords } from './recording-words';
import { MediaKind, Still } from './still';

export interface CardPicture {
  src: string;
  kind: MediaKind;
  plate?: string;
  /** From 0 to 1. */
  watched?: number;
  /** With the length, for the moving preview. */
  contentId?: string | null;
  lengthMs?: number | null;
}

export interface CardFolder {
  source: string;
  path: string;
  link: Address;
}

/**
 * A recording, bookmark, picture, PDF or other file as a card or a row. Picture and title open it,
 * the folder line is its own link, and the menu opens from the three dots or anywhere on it. In a
 * list of them put `appRovingList` on the list and `data-roving-item` on each card.
 */
@Component({
  selector: 'app-item-card',
  imports: [FileName, FolderLine, Icon, MenuFor, RouterLink, Still],
  templateUrl: './item-card.html',
  host: { class: 'block min-w-0' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ItemCard {
  readonly words = input.required<CardWords>();

  readonly picture = input.required<CardPicture>();

  readonly link = input.required<Address>();

  readonly folder = input<CardFolder | null>(null);

  readonly state = input<StateKey | null>(null);

  readonly layout = input<'card' | 'row'>('card');

  readonly menu = input<MenuItem[]>([]);

  /** It stands in a row that scrolls sideways. */
  readonly holdFirst = input(false);

  readonly menuChosen = output<string>();

  private readonly menuFor = viewChild.required(MenuFor);

  protected readonly hidden = computed(() => this.state() === 'hidden');

  protected openMenu(anchor: HTMLElement): void {
    this.menuFor().open(anchor);
  }
}
