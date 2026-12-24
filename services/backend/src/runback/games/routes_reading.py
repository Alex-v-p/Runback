"""Games, their files, and the facts and dates of recordings."""

from uuid import UUID

from fastapi import APIRouter

from runback.activity.service import OWNER
from runback.core.db import DbSession
from runback.core.enums import MediaKind
from runback.core.pagination import Page, PageCursor, PageLimit
from runback.games import playthroughs, reading
from runback.games.routes_shared import Words, Year, saved_out
from runback.games.schemas import FileRef, RecordingItem, SavedOut
from runback.games.schemas_reading import (
    GameDetail,
    GameList,
    RecordingDateIn,
    RecordingDetail,
    RecordingTitleIn,
)

router = APIRouter(tags=["games"])


@router.get("/games")
def list_games(
    db: DbSession,
    q: Words = None,
    year: Year = None,
    source_id: UUID | None = None,
    sort: reading.GameSort = "title",
) -> GameList:
    """Every game with its files over all years and sources. Not paged: a library has tens of games."""
    return reading.list_games(db, query=q, year=year, source_id=source_id, sort=sort)


@router.get("/games/{game_id}")
def get_game(db: DbSession, game_id: UUID) -> GameDetail:
    return reading.get_game(db, game_id)


@router.get("/games/{game_id}/recordings")
def list_game_recordings(
    db: DbSession,
    game_id: UUID,
    year: Year = None,
    source_id: UUID | None = None,
    playthrough_id: UUID | None = None,
    sort: reading.RecordingSort = "oldest",
    cursor: PageCursor = None,
    limit: PageLimit = 50,
) -> Page[RecordingItem]:
    items, next_cursor, total = reading.list_recordings_of_game(
        db,
        game_id,
        year=year,
        source_id=source_id,
        playthrough_id=playthrough_id,
        sort=sort,
        cursor=cursor,
        limit=limit,
    )

    return Page(items=items, next_cursor=next_cursor, total=total)


@router.get("/games/{game_id}/files")
def list_game_files(
    db: DbSession,
    game_id: UUID,
    kind: MediaKind | None = None,
    year: Year = None,
    source_id: UUID | None = None,
    cursor: PageCursor = None,
    limit: PageLimit = 50,
) -> Page[FileRef]:
    items, next_cursor, total = reading.list_files_of_game(
        db, game_id, media_kind=kind, year=year, source_id=source_id, cursor=cursor, limit=limit
    )

    return Page(items=items, next_cursor=next_cursor, total=total)


@router.get("/games/{game_id}/possible-recordings")
def list_possible_game_recordings(
    db: DbSession, game_id: UUID, cursor: PageCursor = None, limit: PageLimit = 50
) -> Page[RecordingItem]:
    """Recordings without a game that may belong here. Answer with a correction or a refusal."""
    items, next_cursor, total = reading.list_possible_recordings(db, game_id, cursor=cursor, limit=limit)

    return Page(items=items, next_cursor=next_cursor, total=total)


@router.get("/recordings/without-game")
def list_recordings_without_game(
    db: DbSession, cursor: PageCursor = None, limit: PageLimit = 50
) -> Page[RecordingItem]:
    items, next_cursor, total = reading.list_recordings_without_game(db, cursor=cursor, limit=limit)

    return Page(items=items, next_cursor=next_cursor, total=total)


@router.get("/recordings/{recording_id}/meaning")
def get_recording_meaning(db: DbSession, recording_id: UUID) -> RecordingDetail:
    """Its game, date, versions, links and corrections, each with the reason."""
    return reading.get_recording(db, recording_id)


@router.put("/recordings/{recording_id}/date")
def set_recording_date(db: DbSession, recording_id: UUID, request: RecordingDateIn) -> SavedOut:
    return saved_out(
        playthroughs.set_recording_date(
            db, recording_id, request.recorded_local, request.recorded_precision, actor=OWNER
        )
    )


@router.delete("/recordings/{recording_id}/date")
def clear_recording_date(db: DbSession, recording_id: UUID) -> SavedOut:
    """Goes back to the date that the names give."""
    return saved_out(playthroughs.clear_recording_date(db, recording_id, actor=OWNER))


@router.put("/recordings/{recording_id}/title")
def rename_recording(db: DbSession, recording_id: UUID, request: RecordingTitleIn) -> SavedOut:
    return saved_out(playthroughs.rename_recording(db, recording_id, request.title, actor=OWNER))
