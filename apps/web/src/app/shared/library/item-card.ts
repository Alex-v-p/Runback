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
import { formatWatchedShare } from '../../core/format/durations';
import { MenuFor } from '../layers/menu-for';
import type { MenuItem } from '../layers/menus';
import { Icon } from '../ui/icon';
import { nextId } from '../ui/ids';
import { TickBox } from '../ui/tick-box';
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
 * the folder line is its own link, and the menu opens from the three dots or anywhere on it. For a
 * list of them put `appRovingList` on the list. While `selecting`, a press anywhere on it ticks, and
 * its links, menu and moving preview are gone.
 */
@Component({
  selector: 'app-item-card',
  imports: [FileName, FolderLine, Icon, MenuFor, RouterLink, Still, TickBox],
  templateUrl: './item-card.html',
  host: { class: 'block min-w-0', '[attr.data-roving-item]': 'itemId()' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ItemCard {
  /** Tells Back which card to return to, also when two have the same link. */
  readonly itemId = input.required<string>();

  readonly words = input.required<CardWords>();

  readonly picture = input.required<CardPicture>();

  readonly link = input.required<Address>();

  readonly folder = input<CardFolder | null>(null);

  readonly state = input<StateKey | null>(null);

  readonly layout = input<'card' | 'row'>('card');

  readonly menu = input<MenuItem[]>([]);

  /** It stands in a row that scrolls sideways. */
  readonly holdFirst = input(false);

  readonly selecting = input(false);

  readonly ticked = input(false);

  readonly menuChosen = output<string>();

  /** While selecting: the card was pressed; true when Shift was held. */
  readonly toggled = output<boolean>();

  private readonly menuFor = viewChild.required(MenuFor);

  protected readonly factsId = nextId('card-facts');

  protected readonly hidden = computed(() => this.state() === 'hidden');

  /** What the picture shows in signs: the state, the length and how far it was watched. */
  protected readonly facts = computed(() => {
    const state = this.state();
    const { plate, watched = 0 } = this.picture();

    return [state && STATES[state].label, plate, watched > 0 && formatWatchedShare(watched, 1)]
      .filter(Boolean)
      .join(', ');
  });

  protected openMenu(anchor: HTMLElement): void {
    this.menuFor().open(anchor);
  }

  protected onPress(event: MouseEvent): void {
    if (this.selecting()) {
      event.preventDefault();
      this.toggled.emit(event.shiftKey);
    }
  }

  /** A link without its address is not pressed by the keyboard on its own. */
  protected onTitleKey(event: KeyboardEvent): void {
    if (this.selecting() && (event.key === 'Enter' || event.key === ' ')) {
      event.preventDefault();

      // Held down it ticks once.
      if (!event.repeat) {
        this.toggled.emit(event.shiftKey);
      }
    }
  }

  /** While selecting nothing opens a menu, not the browser's own either. */
  protected onContextMenu(event: Event): void {
    if (this.selecting()) {
      event.preventDefault();
    }
  }
}
