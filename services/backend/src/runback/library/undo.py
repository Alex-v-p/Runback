"""Undoing a change the owner made here. It is a new event that points at the one it corrects.

Allowed without a time limit, as long as the same fields still hold what that change put there and no
later change to them stands.
"""

from collections.abc import Callable
from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from sqlalchemy import ARRAY, Text, literal, select, tuple_
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.activity.safety import NOT_KEPT
from runback.activity.undo import REASONS, UNDO_KEY_PREFIX, changed_field, newer_changes
from runback.core.config import get_settings
from runback.core.db import Json
from runback.core.errors import Conflict, NotFound
from runback.library import bookmarks, earlier_versions, notes, saved_searches
from runback.library.history import record_change
from runback.library.models import Bookmark, Note, SavedSearch
from runback.library.saved_searches import SavedSearchEdit
from runback.moments.models import Moment


class UndoResult(BaseModel):
    event_id: UUID = Field(description="The new event. Undoing this one does the change again.")
    position_left: bool = Field(
        False,
        description="Only for a carry-over: the owner watched since, so the position was not moved back.",
    )


def undo(db: Session, event_id: UUID) -> UndoResult:
    # Locked, so that pressing undo twice corrects the event once.
    event = db.scalar(select(ActivityEvent).where(ActivityEvent.id == event_id).with_for_update())
    undo_change = UNDO_BY_ACTION.get(event.action) if event else None

    if event is None or event.outcome != "succeeded" or undo_change is None:
        raise NotFound("There is nothing to undo for this change.", code="nothing_to_undo")

    if db.scalar(select(ActivityEvent.id).where(ActivityEvent.corrects_event_id == event_id).limit(1)):
        raise Conflict("This change was undone already.", code="already_undone")

    result = undo_change(db, event)

    return result if isinstance(result, UndoResult) else UndoResult(event_id=result)


def _undo_bookmark_added(db: Session, event: ActivityEvent) -> UUID:
    changes = _changes(event)
    holder = _bookmark_text(db, _target(event))
    _require_unchanged(db, event, holder, {name: changes[name] for name in ("title", "note")})

    return bookmarks.remove_bookmark(db, _target(event), corrects_event_id=event.id).event_id


def _undo_bookmarks_added(db: Session, event: ActivityEvent) -> UUID:
    ids = [UUID(bookmark_id) for bookmark_id in _changes(event)["bookmark_ids"]]
    # Bookmarks removed one by one since then are gone already.
    live = db.scalars(
        select(Bookmark).where(Bookmark.id.in_(ids), Bookmark.deleted_at.is_(None)).with_for_update()
    ).all()

    if any(bookmark.title or bookmark.note for bookmark in live):
        raise _changed_since()

    group = record_change(
        db,
        "bookmarks.removed",
        target_type="bookmark_group",
        target_id=_target(event),
        target_label=None,
        summary=event.summary,
        changes={"bookmark_ids": [bookmark.id for bookmark in live]},
        corrects_event_id=event.id,
    )

    for bookmark in live:
        bookmarks.remove_bookmark(db, bookmark.id, parent_event_id=group.id)

    return group.id


def _undo_bookmarks_removed(db: Session, event: ActivityEvent) -> UUID:
    ids = [UUID(bookmark_id) for bookmark_id in _changes(event)["bookmark_ids"]]
    group = record_change(
        db,
        "bookmarks.added",
        target_type="bookmark_group",
        target_id=_target(event),
        target_label=None,
        summary=event.summary,
        changes={"bookmark_ids": ids},
        corrects_event_id=event.id,
    )

    for bookmark_id in ids:
        bookmarks.restore_bookmark(db, bookmark_id, parent_event_id=group.id)

    return group.id


def _undo_bookmark_changed(db: Session, event: ActivityEvent) -> UUID:
    changes = _changes(event)
    _require_unchanged(db, event, _bookmark_text(db, _target(event)), changes)
    before = {name: change["before"] for name, change in changes.items()}
    change = bookmarks.change_bookmark(db, _target(event), before, corrects_event_id=event.id)

    return _made(change.event_id)


def _undo_bookmark_removed(db: Session, event: ActivityEvent) -> UUID:
    return _made(bookmarks.restore_bookmark(db, _target(event), corrects_event_id=event.id).event_id)


def _undo_note_added(db: Session, event: ActivityEvent) -> UUID:
    _require_unchanged(db, event, _live(db.get(Note, _target(event))), _changes(event))

    return notes.remove_note(db, _target(event), corrects_event_id=event.id).event_id


def _undo_note_changed(db: Session, event: ActivityEvent) -> UUID:
    changes = _changes(event)
    _require_unchanged(db, event, _live(db.get(Note, _target(event))), changes)
    change = notes.change_note(db, _target(event), changes["body"]["before"], corrects_event_id=event.id)

    return _made(change.event_id)


def _undo_note_removed(db: Session, event: ActivityEvent) -> UUID:
    return _made(notes.restore_note(db, _target(event), corrects_event_id=event.id).event_id)


def _undo_saved_search_added(db: Session, event: ActivityEvent) -> UUID:
    row = _live(db.get(SavedSearch, _target(event)))

    # Compared by time, because the words that it searches for are not in the history.
    if row.updated_at != datetime.fromisoformat(_changes(event)["updated_at"]):
        raise _changed_since()

    return saved_searches.remove_saved_search(db, _target(event), corrects_event_id=event.id).event_id


def _undo_saved_search_changed(db: Session, event: ActivityEvent) -> UUID:
    changes = _changes(event)

    if "search_changed" in changes:
        # The words are not in the history, so there is nothing to go back to.
        raise Conflict("Only the name of a saved search can be changed back.", code="not_undoable")

    _require_unchanged(db, event, _live(db.get(SavedSearch, _target(event))), changes)
    edit = SavedSearchEdit(name=changes["name"]["before"])

    return _made(
        saved_searches.change_saved_search(db, _target(event), edit, corrects_event_id=event.id).event_id
    )


def _undo_saved_search_removed(db: Session, event: ActivityEvent) -> UUID:
    change = saved_searches.restore_saved_search(db, _target(event), corrects_event_id=event.id)

    return _made(change.event_id)


def _undo_carry_over(db: Session, event: ActivityEvent) -> UndoResult:
    event_id, position_left = earlier_versions.undo_carry_over(
        db, _target(event), _changes(event), event_id=event.id
    )

    return UndoResult(event_id=event_id, position_left=position_left)


def _carry_over_again(db: Session, event: ActivityEvent) -> UndoResult:
    event_id, position_left = earlier_versions.undo_carry_over(
        db, _target(event), _changes(event), event_id=event.id, again=True
    )

    return UndoResult(event_id=event_id, position_left=position_left)


UNDO_BY_ACTION: dict[str, Callable[[Session, ActivityEvent], UUID | UndoResult]] = {
    "bookmark.added": _undo_bookmark_added,
    "bookmark.changed": _undo_bookmark_changed,
    "bookmark.removed": _undo_bookmark_removed,
    "bookmark.restored": _undo_bookmark_added,
    "bookmarks.added": _undo_bookmarks_added,
    "bookmarks.removed": _undo_bookmarks_removed,
    "note.added": _undo_note_added,
    "note.changed": _undo_note_changed,
    "note.removed": _undo_note_removed,
    "note.restored": _undo_note_added,
    "saved_search.added": _undo_saved_search_added,
    "saved_search.changed": _undo_saved_search_changed,
    "saved_search.removed": _undo_saved_search_removed,
    "saved_search.restored": _undo_saved_search_added,
    "file.carried_over": _undo_carry_over,
    "file.carry_over_undone": _carry_over_again,
}


# ---------------------------------------------------------------- helpers


def _target(event: ActivityEvent) -> UUID:
    assert event.target_id is not None

    return UUID(event.target_id)


def _changes(event: ActivityEvent) -> Json:
    return event.changes or {}


def _made(event_id: UUID | None) -> UUID:
    """The event of the correction. None means that everything was as before already."""
    if event_id is None:
        raise _changed_since()

    return event_id


def _bookmark_text(db: Session, bookmark_id: UUID) -> Bookmark | Moment:
    bookmark = _live(db.get(Bookmark, bookmark_id))

    return bookmark if bookmark.moment_id is None else db.get_one(Moment, bookmark.moment_id)


def _live[Row: (Bookmark, Note, SavedSearch)](row: Row | None) -> Row:
    if row is None or row.deleted_at is not None:
        raise _changed_since()

    return row


def _require_unchanged(db: Session, event: ActivityEvent, row: object, changes: Json) -> None:
    """`changes` maps a field to its value before and after."""
    # The altered text must never be written over the owner's.
    if any(NOT_KEPT in change for change in changes.values()):
        raise Conflict(REASONS["not_kept"], code="not_kept")

    # The values alone don't tell: after A to B, back to A and to B again, they fit the first change.
    moment = (event.occurred_at, event.id)
    newer = newer_changes(db, {changed_field(event, name): moment for name in changes}, except_for={event.id})

    if newer or any(getattr(row, name) != change["after"] for name, change in changes.items()):
        raise _changed_since_by(db, event, changes)


def _changed_since_by(db: Session, event: ActivityEvent, changes: Json) -> Conflict:
    """Names the newest later change to the same fields, when the history holds one that still stands."""
    later = db.scalars(
        select(ActivityEvent)
        .where(
            ActivityEvent.target_type == event.target_type,
            ActivityEvent.target_id == event.target_id,
            ActivityEvent.changes.has_any(literal(sorted(changes), ARRAY(Text))),
            tuple_(ActivityEvent.occurred_at, ActivityEvent.id) > tuple_(event.occurred_at, event.id),
        )
        .order_by(ActivityEvent.occurred_at.desc(), ActivityEvent.id.desc())
    )

    for item in later:
        undo_key = f"{UNDO_KEY_PREFIX}{item.id}"
        was_undone = db.scalar(select(ActivityEvent.id).where(ActivityEvent.idempotency_key == undo_key))

        if was_undone is None and not (item.idempotency_key or "").startswith(UNDO_KEY_PREFIX):
            when = item.occurred_at.astimezone(ZoneInfo(get_settings().timezone))

            return Conflict(
                f"This was changed again on {when.day} {when:%B} at {when:%H:%M}. Undo that change first.",
                code="changed_since",
            )

    return _changed_since()


def _changed_since() -> Conflict:
    return Conflict("This has changed since, so it cannot be undone.", code="changed_since")
