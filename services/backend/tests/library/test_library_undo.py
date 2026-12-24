"""An undo next to an edit that is being saved at the same moment, and undoing one part of a group."""

import threading
from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from runback.core.db import session_scope
from runback.core.errors import Conflict
from runback.library import bookmarks, notes, saved_searches
from runback.library.bookmarks import BookmarkInput
from runback.library.models import Bookmark, Note, SavedSearch
from runback.library.notes import NoteInput
from runback.library.saved_searches import SavedSearchEdit, SavedSearchInput, SearchDefinition
from runback.library.undo import undo
from runback.moments.models import Moment
from tests.library.builder import LibraryBuilder

PICTURE = "Recordings/2025/Terraria/Run B/Images/Lookout.png"
PDF = "Recordings/2025/Terraria/Run B/Notes/Field notes.pdf"

type Edit = Callable[[Any, str], UUID | None]


def _note(db: Any, entry_id: UUID, _content_id: UUID) -> tuple[UUID, Edit, Callable[[Any], str | None]]:
    note = notes.add_note(db, NoteInput(entry_id=entry_id, body="A")).note.id

    return (
        note,
        lambda db, body: notes.change_note(db, note, body).event_id,
        lambda db: db.get_one(Note, note).body,
    )


def _moment(db: Any, _entry_id: UUID, content_id: UUID) -> tuple[UUID, Edit, Callable[[Any], str | None]]:
    given = BookmarkInput(content_id=content_id, position_ms=9_000, title="A")
    mark = bookmarks.add_bookmark(db, given).bookmark.id

    def title(db: Session) -> str | None:
        return db.get_one(Moment, db.get_one(Bookmark, mark).moment_id).title

    return mark, lambda db, name: bookmarks.change_bookmark(db, mark, {"title": name}).event_id, title


def _search(db: Any, _entry_id: UUID, _content_id: UUID) -> tuple[UUID, Edit, Callable[[Any], str | None]]:
    given = SavedSearchInput(name="A", search=SearchDefinition(q="x"))
    search = saved_searches.add_saved_search(db, given).saved_search.id

    def rename(db: Any, name: str) -> UUID | None:
        return saved_searches.change_saved_search(db, search, SavedSearchEdit(name=name)).event_id

    return search, rename, lambda db: db.get_one(SavedSearch, search).name


@pytest.mark.parametrize("make", [_note, _moment, _search])
def test_an_undo_waits_for_an_edit_that_is_being_saved(committed_database: Engine, make: Callable):
    with session_scope() as db:
        build = LibraryBuilder(db)
        entry = build.video(build.source("Clips"), "a.mp4")
        _, change, read = make(db, entry.id, entry.content_id)

    with session_scope() as db:
        event_id = change(db, "B")

    refused: list[str] = []

    def take_back() -> None:
        try:
            with session_scope() as db:
                undo(db, event_id)
        except Conflict as problem:
            refused.append(problem.code)

    second = threading.Thread(target=take_back)

    with session_scope() as db:
        change(db, "C")
        second.start()
        _wait_until_blocked(committed_database)

    second.join(timeout=20)

    with session_scope() as db:
        assert read(db) == "C"

    assert refused == ["changed_since"]


def _wait_until_blocked(engine: Engine) -> None:
    waiting = text(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
        " AND wait_event_type = 'Lock'"
    )

    with engine.connect() as connection:
        for _ in range(500):
            if connection.scalar(waiting):
                return

            connection.rollback()
            threading.Event().wait(0.02)

    raise AssertionError("The undo did not wait")


def test_one_part_can_be_undone_after_the_group_was_undone_and_put_back(api, db, share, signed_in_client):
    given = {"entry_ids": [str(share[path].id) for path in (PICTURE, PDF)]}
    added = api("POST", "/bookmarks/files", json=given)
    undone = api("POST", f"/undo/{added['event_id']}")
    api("POST", f"/undo/{undone['event_id']}")
    parts = signed_in_client.get("/api/activity", params={"parent_id": added["event_id"]}).json()["items"]

    api("POST", f"/undo/{parts[0]['id']}")

    assert len(api.get("/bookmarks")["items"]) == 1
