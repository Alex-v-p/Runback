"""Browsing, search and what the owner keeps while browsing."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from runback.core.db import DbSession
from runback.core.pagination import Page, PageCursor, PageLimit
from runback.library import (
    bookmarks,
    browse_state,
    earlier_versions,
    folders,
    games,
    items,
    notes,
    playback,
    recordings,
    saved_searches,
    undo,
)
from runback.library import search as library_search
from runback.library.inputs import MAX_INTEGER, SearchText

router = APIRouter(prefix="/library", tags=["library"])


# ---------------------------------------------------------------- sources, folders and files


@router.get("/sources")
def list_library_sources(db: DbSession) -> list[folders.LibrarySource]:
    """Sources with their year folders, counts and health. Removed sources are left out."""
    return folders.list_sources(db)


@router.get("/folder")
def get_library_folder(
    db: DbSession,
    source: Annotated[str, Query(max_length=200, description="The key of the source.")],
    path: Annotated[str, Query(max_length=8192, description="Empty for the top of the source.")] = "",
) -> folders.LibraryFolder:
    """The folder at a path. List what is in it with `within=folder`."""
    return folders.open_folder(db, source, path)


@router.get("/items")
def list_library_items(db: DbSession, query: Annotated[items.ItemListQuery, Query()]) -> items.ItemPage:
    """Files and folders: of one folder, or of the whole library with filters."""
    return items.list_items(db, query)


@router.get("/items/{entry_id}")
def get_library_item(db: DbSession, entry_id: UUID) -> folders.LibraryItemDetail:
    """One file or folder. The id survives renames and moves, and also opens a hidden file."""
    return folders.open_item(db, entry_id)


@router.post("/items/{entry_id}/opened", status_code=204)
def mark_library_item_opened(db: DbSession, entry_id: UUID, given: playback.OpenedInput) -> None:
    playback.mark_opened(db, entry_id, given)


@router.post("/items/{entry_id}/carry-over")
def carry_over_owner_data(
    db: DbSession, entry_id: UUID, given: earlier_versions.CarryOverInput
) -> earlier_versions.CarryOver:
    """Moves bookmarks, notes and position of a replaced version to the file as it is now."""
    return earlier_versions.carry_over(db, entry_id, given)


@router.get("/recent")
def list_recent_items(
    db: DbSession, limit: PageLimit = 50, cursor: PageCursor = None
) -> Page[playback.RecentItem]:
    return playback.list_recent(db, limit=limit, cursor=cursor)


# ---------------------------------------------------------------- games


@router.get("/games")
def list_library_games(db: DbSession, limit: PageLimit = 50, cursor: PageCursor = None) -> games.GamePage:
    return games.list_games(db, limit=limit, cursor=cursor)


@router.get("/games/{game_id}")
def get_library_game(db: DbSession, game_id: UUID) -> games.LibraryGameDetail:
    """A game with its files counted per year and source. List them with the `game_id` filter."""
    return games.open_game(db, game_id)


# ---------------------------------------------------------------- recordings and playback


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


# ---------------------------------------------------------------- search


@router.get("/search")
def search_library(
    db: DbSession, query: Annotated[library_search.SearchQuery, Query()]
) -> library_search.SearchResults:
    """The first hits of every kind of result, with the number of all."""
    return library_search.search(db, query)


@router.get("/search/{group}")
def search_library_group(
    db: DbSession,
    group: library_search.SearchGroupName,
    query: Annotated[library_search.SearchGroupQuery, Query()],
) -> library_search.SearchHitPage:
    """All hits of one kind, page by page."""
    return library_search.search_group(db, group, query, limit=query.limit, cursor=query.cursor)


@router.get("/quick-open")
def quick_open(
    db: DbSession, q: Annotated[SearchText, Query()], limit: Annotated[int, Query(ge=1, le=50)] = 12
) -> list[library_search.QuickOpenHit]:
    """Games, folders, recordings and saved searches by name."""
    return library_search.quick_open(db, q, limit=limit)


# ---------------------------------------------------------------- bookmarks


@router.get("/bookmarks")
def list_bookmarks(
    db: DbSession, query: Annotated[bookmarks.BookmarkListQuery, Query()]
) -> Page[bookmarks.LibraryBookmark]:
    """Newest first. Bookmarks on hidden, missing or replaced files are listed too, and say so."""
    return bookmarks.list_bookmarks(db, query)


@router.post("/bookmarks")
def add_bookmark(db: DbSession, given: bookmarks.BookmarkInput) -> bookmarks.BookmarkChange:
    """Repeating the request returns the bookmark that is already there."""
    return bookmarks.add_bookmark(db, given)


@router.post("/bookmarks/files")
def bookmark_files(db: DbSession, given: bookmarks.BulkBookmarkInput) -> bookmarks.BulkBookmarkChange:
    return bookmarks.bookmark_files(db, given.entry_ids)


@router.patch("/bookmarks/{bookmark_id}")
def change_bookmark(
    db: DbSession, bookmark_id: UUID, given: bookmarks.BookmarkText
) -> bookmarks.BookmarkChange:
    return bookmarks.change_bookmark(db, bookmark_id, given.model_dump(exclude_unset=True))


@router.delete("/bookmarks/{bookmark_id}")
def remove_bookmark(db: DbSession, bookmark_id: UUID) -> bookmarks.BookmarkRemoval:
    return bookmarks.remove_bookmark(db, bookmark_id)


# ---------------------------------------------------------------- notes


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


# ---------------------------------------------------------------- saved searches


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


# ---------------------------------------------------------------- undo and list state


@router.post("/undo/{event_id}")
def undo_library_change(db: DbSession, event_id: UUID) -> undo.UndoResult:
    """For changes to bookmarks, notes and saved searches, and for carrying them over."""
    return undo.undo(db, event_id)


@router.get("/browse-state/{key}")
def get_browse_state(db: DbSession, key: browse_state.BrowseKey) -> browse_state.BrowseStateValues:
    return browse_state.read_browse_state(db, key)


@router.put("/browse-state/{key}", status_code=204)
def save_browse_state(
    db: DbSession, key: browse_state.BrowseKey, state: browse_state.BrowseStateValues
) -> None:
    browse_state.save_browse_state(db, key, state)
