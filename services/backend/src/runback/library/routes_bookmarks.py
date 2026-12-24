"""Bookmarks."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from runback.core.db import DbSession
from runback.core.pagination import Page
from runback.library import (
    bookmarks,
)

router = APIRouter(prefix="/library", tags=["library"])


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
