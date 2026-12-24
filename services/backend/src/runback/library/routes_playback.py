"""Recordings, the place in them, and what the owner opened."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from runback.core.db import DbSession
from runback.core.pagination import Page, PageCursor, PageLimit
from runback.library import (
    playback,
    recordings,
)
from runback.library.inputs import MAX_INTEGER

router = APIRouter(prefix="/library", tags=["library"])


@router.post("/items/{entry_id}/opened", status_code=204)
def mark_library_item_opened(db: DbSession, entry_id: UUID, given: playback.OpenedInput) -> None:
    playback.mark_opened(db, entry_id, given)


@router.get("/recent")
def list_recent_items(
    db: DbSession, limit: PageLimit = 50, cursor: PageCursor = None
) -> Page[playback.RecentItem]:
    return playback.list_recent(db, limit=limit, cursor=cursor)


@router.get("/recordings/{recording_id}")
def get_library_recording(db: DbSession, recording_id: UUID) -> recordings.LibraryRecording:
    """What the player needs: versions, where they are, where the owner was, and what comes next."""
    return recordings.open_recording(db, recording_id)


@router.get("/recordings/{recording_id}/link")
def resolve_recording_link(
    db: DbSession,
    recording_id: UUID,
    content_id: UUID | None = None,
    position_ms: Annotated[int, Query(ge=0, le=MAX_INTEGER)] = 0,
) -> recordings.ResolvedLink:
    """Where a saved link leads now. `position_ms` is on the timeline of `content_id`."""
    return recordings.resolve_link(db, recording_id, content_id, position_ms)


@router.get("/positions/{content_id}")
def get_playback_position(db: DbSession, content_id: UUID) -> playback.ResumePoint | None:
    """Null when the owner has not watched it, also not in a copy with a checked alignment."""
    return playback.read_position(db, content_id)


@router.put("/positions/{content_id}")
def save_playback_position(
    db: DbSession, content_id: UUID, given: playback.PositionInput
) -> playback.ResumePoint:
    return playback.save_position(db, content_id, given)


@router.get("/continue-watching")
def list_continue_watching(
    db: DbSession, limit: PageLimit = 20, cursor: PageCursor = None
) -> Page[playback.ContinueItem]:
    return playback.list_continue_watching(db, limit=limit, cursor=cursor)


@router.delete("/continue-watching/{recording_id}", status_code=204)
def dismiss_continue_watching(db: DbSession, recording_id: UUID) -> None:
    """Takes it out of the list. The position stays, and playing it brings it back."""
    playback.dismiss_from_continue_watching(db, recording_id, dismissed=True)


@router.put("/continue-watching/{recording_id}", status_code=204)
def restore_continue_watching(db: DbSession, recording_id: UUID) -> None:
    """Undoes taking it out of the list."""
    playback.dismiss_from_continue_watching(db, recording_id, dismissed=False)


@router.get("/next-sessions")
def list_next_sessions(
    db: DbSession, limit: Annotated[int, Query(ge=1, le=50)] = 10
) -> list[playback.NextSession]:
    """What follows the last finished recording of each playthrough."""
    return playback.list_next_sessions(db, limit=limit)
