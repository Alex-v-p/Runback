"""Undoing a change that was made in the library."""

from uuid import UUID

from fastapi import APIRouter

from runback.core.db import DbSession
from runback.library import (
    undo,
)

router = APIRouter(prefix="/library", tags=["library"])


@router.post("/undo/{event_id}")
def undo_library_change(db: DbSession, event_id: UUID) -> undo.UndoResult:
    """For changes to bookmarks, notes and saved searches, and for carrying them over."""
    return undo.undo(db, event_id)
