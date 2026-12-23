"""Undoing the decisions of this package, for the history.

The history compares the present values of an event's fields with the recorded ones and refuses when they
differ. What follows from the restored values is worked out once, just before the commit.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import event as orm_events
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.activity.service import APP
from runback.core.db import Base
from runback.games.changes import (
    ACTIVE,
    EARLIER_CHECK,
    EXISTS,
    ROW_TYPES,
    TYPE_NAMES,
    ChangeSet,
    read_field,
    save_event,
    write_field,
)
from runback.games.decisions import leave_wrong_playthroughs
from runback.games.models import (
    CompanionLink,
    DismissedSuggestion,
    Game,
    GameAlias,
    GameRule,
    Playthrough,
    Recording,
    Rendition,
)
from runback.games.pairs import check_alignment
from runback.games.refresh import lock_library, refresh_library

# Keys of `Session.info`, for the work that waits for the commit.
IS_LISTENING = "games_undo_listening"
REFRESH_PLANNED = "games_refresh_planned"
MOVED_CONTENTS = "games_moved_contents"


def current_values(db: Session, event: ActivityEvent, *, lock: bool = True) -> Mapping[str, Any] | None:
    """What the changed fields hold now, or None when a row is gone. `lock`: nothing may change them
    until the transaction ends.
    """
    if lock:
        lock_library(db)

    values: dict[str, Any] = {}

    for name in event.changes or {}:
        row_type, row_id, field_name = _parse(event, name)
        row = _find(db, row_type, row_id, lock=lock)

        if field_name == EXISTS:
            values[name] = row is not None
        elif row is None:
            return None
        else:
            values[name] = read_field(row, field_name)

            # Without the row, newer decisions would lead to something that is gone.
            if field_name == ACTIVE and values[name] and _used_elsewhere(db, row, event):
                values[name] = "in use"

    return values


def restore_values(db: Session, event: ActivityEvent, values: Mapping[str, Any]) -> None:
    """Puts the values back."""
    lock_library(db)
    moved: set[UUID] = db.info.setdefault(MOVED_CONTENTS, set())

    # The result of a check goes last: moving a copy to another recording clears it.
    for name, value in sorted(values.items(), key=lambda item: item[0].endswith(EARLIER_CHECK)):
        row_type, row_id, field_name = _parse(event, name)
        row = _find(db, row_type, row_id)

        if field_name == EXISTS:
            if value and row is None and row_type == "dismissed_suggestion":
                db.add(DismissedSuggestion(key=row_id))
            elif not value and row is not None:
                db.delete(row)
        elif row is not None:
            write_field(row, field_name, _from_json(row, field_name, value))

            if isinstance(row, Rendition):
                moved.add(row.content_id)

    db.flush()

    db.info[REFRESH_PLANNED] = True

    # Once per session: SQLAlchemy ignores a second registration of the same function.
    if not db.info.get(IS_LISTENING):
        db.info[IS_LISTENING] = True
        orm_events.listen(db, "before_commit", _finish_before_commit)


def _finish_before_commit(db: Session) -> None:
    if not db.info.pop(REFRESH_PLANNED, False):
        return

    moved: set[UUID] = db.info.pop(MOVED_CONTENTS, set())
    refresh_library(db)
    changes = ChangeSet(db)
    left = leave_wrong_playthroughs(db, changes)

    if left:
        # The undone change is older than their grouping, so the owner has to be able to see this.
        refresh_library(db)
        save_event(
            db,
            actor=APP,
            action="playthrough.recordings_left",
            target_type="library",
            target_id=None,
            target_label=None,
            summary=f"{len(left)} recordings left a playthrough that they no longer belong to after an undo.",
            changes=changes,
        )

    unchecked = select(Rendition.content_id).where(
        Rendition.content_id.in_(moved),
        Rendition.home_recording_id.is_not(None),
        Rendition.evidence.is_(None),
    )

    # Last: queuing holds a lock on the job until the transaction ends.
    for content_id in db.scalars(unchecked.order_by(Rendition.content_id)).all():
        check_alignment(db, content_id, actor=APP)


def _used_elsewhere(db: Session, row: Base, event: ActivityEvent) -> bool:
    """Whether something the owner decided outside this decision refers to a game or playthrough."""
    uses: list[tuple[Any, Any]]

    if isinstance(row, Game):
        uses = [
            (GameRule, (GameRule.game_id == row.id) & GameRule.revoked_at.is_(None)),
            (Game, Game.merged_into_id == row.id),
            (
                GameAlias,
                (GameAlias.game_id == row.id)
                & (GameAlias.origin == "owner")
                & (GameAlias.state == "accepted"),
            ),
            (CompanionLink, (CompanionLink.game_id == row.id) & (CompanionLink.state == "accepted")),
            (
                Playthrough,
                (Playthrough.game_id == row.id)
                & (Playthrough.origin == "owner")
                & Playthrough.removed_at.is_(None),
            ),
        ]
    elif isinstance(row, Playthrough):
        uses = [
            (
                Recording,
                (Recording.playthrough_id == row.id)
                & (Recording.playthrough_origin == "owner")
                & Recording.merged_into_id.is_(None),
            ),
            (CompanionLink, (CompanionLink.playthrough_id == row.id) & (CompanionLink.state == "accepted")),
        ]
    else:
        return False

    own_rows = _rows_of_decision(db, event)

    return any(
        (TYPE_NAMES[model], str(row_id)) not in own_rows
        for model, condition in uses
        for row_id in db.scalars(select(model.id).where(condition))
    )


def _rows_of_decision(db: Session, event: ActivityEvent) -> set[tuple[str, str]]:
    """The rows that the decision changed, in all of its parts."""
    whole_id = event.parent_event_id or event.id
    items = db.scalars(
        select(ActivityEvent).where(
            or_(ActivityEvent.id == whole_id, ActivityEvent.parent_event_id == whole_id)
        )
    )

    return {_parse(item, name)[:2] for item in items for name in item.changes or {}}


def _parse(event: ActivityEvent, name: str) -> tuple[str, str, str]:
    row, separator, field_name = name.rpartition(".")

    if not separator:
        return event.target_type, event.target_id or "", name

    row_type, _, row_id = row.partition(":")

    return row_type, row_id, field_name


def _find(db: Session, row_type: str, row_id: str, *, lock: bool = True) -> Any:
    model = ROW_TYPES[row_type]
    key = row_id if model is DismissedSuggestion else UUID(row_id)

    return db.get(model, key, populate_existing=True, with_for_update=lock or None)


def _from_json(row: Base, name: str, value: Any) -> Any:
    column = type(row).__table__.columns.get(name)

    # Fields that are not a column hold plain JSON.
    if value is None or column is None:
        return value

    python_type = column.type.python_type

    if python_type is UUID:
        return UUID(value)

    if python_type is datetime:
        return datetime.fromisoformat(value)

    return value
