import { Address, addresses } from '../core/addresses/addresses';
import type { IconName } from '../shared/ui/icon-paths';

export interface MenuLink {
  name: string;
  icon: IconName;
  address: Address;
  /** Home is current only on Home itself; the others also on the pages under them. */
  exact?: boolean;
}

export const LIBRARY_LINKS: MenuLink[] = [
  { name: 'Home', icon: 'home', address: addresses.home(), exact: true },
  { name: 'Games', icon: 'games', address: addresses.games() },
  { name: 'Folders', icon: 'folder', address: addresses.folders() },
  { name: 'Saved', icon: 'bookmark', address: addresses.saved() },
];

export const UPKEEP_LINKS: MenuLink[] = [
  { name: 'Check-up', icon: 'flag', address: addresses.checkUp() },
  { name: 'Activity', icon: 'history', address: addresses.activity() },
  { name: 'Settings', icon: 'settings', address: addresses.settings() },
];
