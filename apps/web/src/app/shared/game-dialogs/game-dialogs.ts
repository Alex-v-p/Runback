/** Rename, Other names, Change cover, Join and Separate of a game. */

import { Injectable } from '@angular/core';

export interface NamedGame {
  id: string;
  title: string;
}

/** After Join or Separate the page of a game that is gone goes to `game` of the change. */
export interface GameChange {
  eventId: string;
  game: NamedGame;
}

@Injectable({ providedIn: 'root' })
export class GameDialogs {
  /** False until slice D1-G: callers then leave the entries out. */
  readonly isBuilt: boolean = false;

  rename(_game: NamedGame): Promise<GameChange | null> {
    return Promise.resolve(null);
  }

  otherNames(_game: NamedGame): Promise<GameChange | null> {
    return Promise.resolve(null);
  }

  changeCover(_game: NamedGame): Promise<GameChange | null> {
    return Promise.resolve(null);
  }

  join(_game: NamedGame): Promise<GameChange | null> {
    return Promise.resolve(null);
  }

  separate(_game: NamedGame): Promise<GameChange | null> {
    return Promise.resolve(null);
  }
}
