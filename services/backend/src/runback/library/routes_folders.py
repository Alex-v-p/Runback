"""Sources, folders, one file, and how the owner looks at a list."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from runback.core.db import DbSession
from runback.library import (
    browse_state,
    folders,
)

router = APIRouter(prefix="/library", tags=["library"])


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


@router.get("/items/{entry_id}")
def get_library_item(db: DbSession, entry_id: UUID) -> folders.LibraryItemDetail:
    """One file or folder. The id survives renames and moves, and also opens a hidden file."""
    return folders.open_item(db, entry_id)


@router.get("/browse-state/{key}")
def get_browse_state(db: DbSession, key: browse_state.BrowseKey) -> browse_state.BrowseStateValues:
    return browse_state.read_browse_state(db, key)


@router.put("/browse-state/{key}", status_code=204)
def save_browse_state(
    db: DbSession, key: browse_state.BrowseKey, state: browse_state.BrowseStateValues
) -> None:
    browse_state.save_browse_state(db, key, state)
