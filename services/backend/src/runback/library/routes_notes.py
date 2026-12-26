"""Notes and saved searches."""

from uuid import UUID

from fastapi import APIRouter

from runback.core.db import DbSession
from runback.library import (
    notes,
    saved_searches,
)

router = APIRouter(prefix="/library", tags=["library"])


@router.get("/notes")
def list_notes(
    db: DbSession, recording_id: UUID | None = None, entry_id: UUID | None = None
) -> list[notes.LibraryNote]:
    """The notes on one recording, file or folder."""
    return notes.list_notes(db, recording_id=recording_id, entry_id=entry_id)


@router.post("/notes")
def add_note(db: DbSession, given: notes.NoteInput) -> notes.NoteChange:
    return notes.add_note(db, given)


@router.patch("/notes/{note_id}")
def change_note(db: DbSession, note_id: UUID, given: notes.NoteBody) -> notes.NoteChange:
    return notes.change_note(db, note_id, given.body)


@router.delete("/notes/{note_id}")
def remove_note(db: DbSession, note_id: UUID) -> notes.NoteRemoval:
    return notes.remove_note(db, note_id)


@router.get("/saved-searches")
def list_saved_searches(db: DbSession) -> list[saved_searches.LibrarySavedSearch]:
    return saved_searches.list_saved_searches(db)


@router.post("/saved-searches")
def add_saved_search(
    db: DbSession, given: saved_searches.SavedSearchInput
) -> saved_searches.SavedSearchChange:
    return saved_searches.add_saved_search(db, given)


@router.get("/saved-searches/{saved_search_id}")
def get_saved_search(db: DbSession, saved_search_id: UUID) -> saved_searches.LibrarySavedSearch:
    return saved_searches.open_saved_search(db, saved_search_id)


@router.patch("/saved-searches/{saved_search_id}")
def change_saved_search(
    db: DbSession, saved_search_id: UUID, given: saved_searches.SavedSearchEdit
) -> saved_searches.SavedSearchChange:
    return saved_searches.change_saved_search(db, saved_search_id, given)


@router.delete("/saved-searches/{saved_search_id}")
def remove_saved_search(db: DbSession, saved_search_id: UUID) -> saved_searches.SavedSearchRemoval:
    return saved_searches.remove_saved_search(db, saved_search_id)
