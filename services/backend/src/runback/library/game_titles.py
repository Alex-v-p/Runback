"""Games as the owner sees them: a game that was merged into another one is that other game."""

from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.games.models import Game


def current_games(db: Session, game_ids: Iterable[UUID | None]) -> dict[UUID, Game]:
    """The game that each id now stands for."""
    wanted = {game_id for game_id in game_ids if game_id is not None}
    games: dict[UUID, Game] = {}
    to_load = wanted

    while to_load:
        found = db.scalars(select(Game).where(Game.id.in_(to_load))).all()
        games |= {game.id: game for game in found}
        to_load = {
            game.merged_into_id
            for game in found
            if game.merged_into_id is not None and game.merged_into_id not in games
        }

    return {game_id: _follow(games, game_id) for game_id in wanted if game_id in games}


def with_merged_games(db: Session, game_ids: Iterable[UUID]) -> set[UUID]:
    """These games and all that were merged into them, whichever of their ids is given."""
    known = {game.id for game in current_games(db, game_ids).values()}
    newest = known

    while newest:
        merged = set(db.scalars(select(Game.id).where(Game.merged_into_id.in_(newest))))
        newest = merged - known
        known = known | newest

    return known


def _follow(games: dict[UUID, Game], game_id: UUID) -> Game:
    game = games[game_id]
    visited = {game.id}

    while game.merged_into_id in games and game.merged_into_id not in visited:
        game = games[game.merged_into_id]
        visited.add(game.id)

    return game
