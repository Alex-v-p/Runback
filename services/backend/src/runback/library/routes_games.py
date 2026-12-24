"""Games, counted by files."""

from uuid import UUID

from fastapi import APIRouter

from runback.core.db import DbSession
from runback.core.pagination import PageCursor, PageLimit
from runback.library import (
    games,
)

router = APIRouter(prefix="/library", tags=["library"])


@router.get("/games")
def list_library_games(db: DbSession, limit: PageLimit = 50, cursor: PageCursor = None) -> games.GamePage:
    return games.list_games(db, limit=limit, cursor=cursor)


@router.get("/games/{game_id}")
def get_library_game(db: DbSession, game_id: UUID) -> games.LibraryGameDetail:
    """A game with its files counted per year and source. List them with the `game_id` filter."""
    return games.open_game(db, game_id)
