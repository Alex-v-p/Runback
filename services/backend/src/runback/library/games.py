"""Games as collections of files across years and sources. What a file belongs to is decided by the
games feature; this only reads it.
"""

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from runback.core.enums import Origin, ReviewState
from runback.core.errors import NotFound
from runback.core.names import natural_sort_key
from runback.core.pagination import Page
from runback.games.models import Game, GameAlias, GameAssignment
from runback.library.availability import availability, is_shown
from runback.library.filters import join_library_facts, recorded_year
from runback.library.game_titles import current_games, with_merged_games
from runback.library.locations import find_thumbnails_of_games
from runback.library.paging import make_cursor, read_cursor_values, read_text
from runback.sources.models import Entry


class GameCounts(BaseModel):
    """Only files that lists show: hidden and missing files are left out."""

    files: int = 0
    videos: int = 0
    images: int = 0
    pdfs: int = 0
    other_files: int = 0
    folders: int = 0
    unavailable_files: int = Field(0, description="Known, but their source or folder cannot be read now.")
    suggested_files: int = Field(0, description="The game is a suggestion the owner has not confirmed.")


class LibraryGameYear(GameCounts):
    year: int | None = Field(description="Null for files without a certain date.")
    source_id: UUID


class LibraryGame(BaseModel):
    id: UUID
    title: str
    origin: Origin
    counts: GameCounts
    years: list[int]
    source_ids: list[UUID]
    last_added_at: datetime | None
    thumbnail_asset_id: UUID | None


class GamePage(Page[LibraryGame]):
    unmatched_files: int = Field(description="Files that no game is known for.")


class LibraryGameAlias(BaseModel):
    id: UUID
    alias: str
    origin: Origin
    state: ReviewState


class LibraryGameDetail(BaseModel):
    game: LibraryGame
    aliases: list[LibraryGameAlias]
    by_year: list[LibraryGameYear] = Field(
        description="One row per year and source, oldest first, unknown last."
    )


@dataclass
class Collected:
    """What was counted for one game."""

    years: list[LibraryGameYear] = field(default_factory=list)
    last_added_at: datetime | None = None


def list_games(db: Session, *, limit: int, cursor: str | None) -> GamePage:
    """In natural title order. A library has hundreds of games, so sorting happens here."""
    collected = _collect(db, None)
    unmatched = sum(row.files for row in collected.pop(None, Collected()).years)
    without_visible_files = _games_with_files(db) - collected.keys()
    games = [
        game
        for game in db.scalars(select(Game).where(Game.merged_into_id.is_(None), Game.removed_at.is_(None)))
        # A game is shown without files too, unless all it has is hidden or gone.
        if game.origin == "owner" or game.id not in without_visible_files
    ]
    ordered = sorted(games, key=_order)
    total = len(ordered)

    if cursor is not None:
        after = tuple(read_cursor_values("games", [read_text, read_text], cursor))
        ordered = [game for game in ordered if _order(game) > after]

    page = ordered[:limit]

    return GamePage(
        items=_to_views(db, page, collected),
        next_cursor=make_cursor("games", _order(page[-1])) if len(ordered) > limit else None,
        total=total,
        unmatched_files=unmatched,
    )


def open_game(db: Session, game_id: UUID) -> LibraryGameDetail:
    """An id of a game that was merged gives the game it was merged into."""
    game = current_games(db, [game_id]).get(game_id)

    if game is None or game.removed_at is not None:
        raise NotFound("This game is not in the library.")

    collected = _collect(db, with_merged_games(db, [game_id]))
    aliases = db.scalars(
        select(GameAlias)
        .where(GameAlias.game_id.in_(with_merged_games(db, [game_id])), GameAlias.state != "rejected")
        .order_by(GameAlias.alias, GameAlias.id)
    )

    return LibraryGameDetail(
        game=_to_views(db, [game], collected)[0],
        aliases=[
            LibraryGameAlias(id=alias.id, alias=alias.alias, origin=alias.origin, state=alias.state)
            for alias in aliases
        ],
        by_year=sorted(
            collected.get(game.id, Collected()).years,
            key=lambda row: (row.year is None, row.year or 0, str(row.source_id)),
        ),
    )


def find_shown_games(db: Session, game_ids: Collection[UUID]) -> dict[UUID, Game]:
    """By current id, without removed games and those whose files are all hidden or gone. Counts nothing,
    so it is fast.
    """
    games = {game.id: game for game in current_games(db, game_ids).values() if game.removed_at is None}
    members = with_merged_games(db, games)
    belongs = GameAssignment.game_id == Game.id
    shown_entry = (
        select(GameAssignment.entry_id)
        .join(Entry, Entry.id == GameAssignment.entry_id)
        .where(belongs, Entry.presence == "present", is_shown())
    )
    rows = db.execute(
        select(
            Game.id,
            exists(select(GameAssignment.entry_id).where(belongs)).label("has_entries"),
            exists(shown_entry).label("has_shown"),
        ).where(Game.id.in_(members))
    ).all()
    current = current_games(db, members)
    with_entries = {current[row.id].id for row in rows if row.has_entries}
    with_shown = {current[row.id].id for row in rows if row.has_shown}

    return {
        game_id: game
        for game_id, game in games.items()
        if game.origin == "owner" or game_id in with_shown or game_id not in with_entries
    }


def load_games(db: Session, game_ids: Collection[UUID]) -> dict[UUID, LibraryGame]:
    """By current id, with their counts."""
    games = {game.id: game for game in current_games(db, game_ids).values()}

    if not games:
        return {}

    collected = _collect(db, with_merged_games(db, games))

    return {view.id: view for view in _to_views(db, games.values(), collected)}


def _order(game: Game) -> tuple[str, str]:
    return natural_sort_key(game.title), str(game.id)


def _collect(db: Session, game_ids: Collection[UUID] | None) -> dict[UUID | None, Collected]:
    """Counts by current game; None collects the files without a game."""
    is_file = Entry.kind == "file"
    kind = func.coalesce(Entry.media_kind, "other")
    year = recorded_year().label("year")
    statement = join_library_facts(
        select(
            GameAssignment.game_id,
            Entry.source_id,
            year,
            func.count().filter(is_file).label("files"),
            func.count().filter(is_file, kind == "video").label("videos"),
            func.count().filter(is_file, kind == "image").label("images"),
            func.count().filter(is_file, kind == "pdf").label("pdfs"),
            func.count().filter(is_file, kind == "other").label("other_files"),
            func.count().filter(Entry.kind == "directory").label("folders"),
            func.count().filter(is_file, availability() != "available").label("unavailable_files"),
            func.count().filter(is_file, GameAssignment.origin == "suggested").label("suggested_files"),
            func.max(Entry.first_seen_at).label("last_added_at"),
        )
    ).where(Entry.presence == "present", Entry.relative_path != "", is_shown())

    if game_ids is not None:
        statement = statement.where(GameAssignment.game_id.in_(game_ids))

    rows = db.execute(statement.group_by(GameAssignment.game_id, Entry.source_id, year)).all()
    current = current_games(db, (row.game_id for row in rows))
    merged: dict[UUID | None, dict[tuple[int | None, UUID], LibraryGameYear]] = {}
    collected: dict[UUID | None, Collected] = {}

    for row in rows:
        values = dict(row._mapping)
        game_id = values.pop("game_id")
        last_added_at = values.pop("last_added_at")
        current_id = current[game_id].id if game_id else None
        counted = LibraryGameYear(**values)
        by_year = merged.setdefault(current_id, {})
        place = (counted.year, counted.source_id)
        # Two games that were merged can both have files of one year in one source.
        by_year[place] = _add(by_year[place], counted) if place in by_year else counted
        target = collected.setdefault(current_id, Collected())
        target.last_added_at = max(last_added_at, target.last_added_at or last_added_at)

    for current_id, by_year in merged.items():
        collected[current_id].years = list(by_year.values())

    return collected


def _add[Counts: GameCounts](total: Counts, more: GameCounts) -> Counts:
    summed = {name: getattr(total, name) + getattr(more, name) for name in GameCounts.model_fields}

    return total.model_copy(update=summed)


def _games_with_files(db: Session) -> set[UUID]:
    """Current ids of games that any entry belongs to, hidden and missing ones included."""
    statement = select(GameAssignment.game_id).where(GameAssignment.game_id.is_not(None)).distinct()

    return {game.id for game in current_games(db, db.scalars(statement).all()).values()}


def _to_views(
    db: Session, games: Collection[Game], collected: dict[UUID | None, Collected]
) -> list[LibraryGame]:
    members = with_merged_games(db, [game.id for game in games])
    current = current_games(db, members)
    thumbnails = {
        current[member].id: asset_id for member, asset_id in find_thumbnails_of_games(db, members).items()
    }
    views = []

    for game in games:
        found = collected.get(game.id, Collected())
        counts = GameCounts()

        for row in found.years:
            counts = _add(counts, row)

        views.append(
            LibraryGame(
                id=game.id,
                title=game.title,
                origin=game.origin,
                counts=counts,
                years=sorted({row.year for row in found.years if row.year is not None}),
                source_ids=sorted({row.source_id for row in found.years}, key=str),
                last_added_at=found.last_added_at,
                thumbnail_asset_id=thumbnails.get(game.id),
            )
        )

    return views
