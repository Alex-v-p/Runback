"""Applying owner decisions so that each can be shown in the history and undone later.

A decision changes rows through a `ChangeSet`, which remembers the value before and after. The history
event stores them as `{"field": {"before": .., "after": ..}}`; a field of another row than the event's own
target is written as `recording:<id>.game_id`. Undo puts the earlier values back when none of these
fields changed since. Values that `refresh_library` works out are never part of a change.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic_core import to_jsonable_python
from sqlalchemy import event as orm_events
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.activity.service import Actor, record
from runback.core import clock
from runback.core.db import Base, Json
from runback.core.names import name_key
from runback.games.models import (
    CompanionLink,
    CopyCandidate,
    DismissedSuggestion,
    Game,
    GameAlias,
    GameRule,
    Playthrough,
    Recording,
    Rendition,
)
from runback.games.refresh import lock_library, refresh_library

EVENT_SOURCE = "library"

ROW_TYPES: dict[str, type[Base]] = {
    "game": Game,
    "game_alias": GameAlias,
    "game_rule": GameRule,
    "playthrough": Playthrough,
    "recording": Recording,
    "rendition": Rendition,
    "copy_candidate": CopyCandidate,
    "companion_link": CompanionLink,
    "dismissed_suggestion": DismissedSuggestion,
}
TYPE_NAMES = {model: name for name, model in ROW_TYPES.items()}

# Not columns. "active" is whether the row is in use: rows that others refer to are never deleted.
# "exists" is whether there is a row at all.
ACTIVE = "active"
EXISTS = "exists"
INACTIVE_COLUMNS: dict[type[Base], str] = {
    Game: "removed_at",
    Playthrough: "removed_at",
    GameRule: "revoked_at",
}


@dataclass(frozen=True)
class FieldChange:
    row_type: str
    row_id: str
    name: str
    before: Any
    after: Any


@dataclass
class ChangeSet:
    db: Session
    fields: list[FieldChange] = field(default_factory=list)

    def set(self, row: Base, **values: Any) -> bool:
        """Sets the columns that differ and says whether anything did."""
        changed = False

        for name, value in values.items():
            before = getattr(row, name)

            if before != value:
                write_field(self.db, row, name, value)
                self._add(row, name, before, value)
                changed = True

        return changed

    def add(self, row: Base) -> None:
        """A new row. Undo puts it out of use, or deletes it when nothing can refer to it."""
        self.db.add(row)
        self.db.flush()
        name = ACTIVE if type(row) in INACTIVE_COLUMNS else EXISTS
        self._add(row, name, False, True)

    def note_added(self, row: Base) -> None:
        """For a row that the refresh made as a direct result of this decision."""
        self._add(row, ACTIVE, False, True)

    def deactivate(self, row: Base) -> None:
        if getattr(row, INACTIVE_COLUMNS[type(row)]) is None:
            write_field(self.db, row, ACTIVE, False)
            self._add(row, ACTIVE, True, False)

    def delete(self, row: DismissedSuggestion) -> None:
        self._add(row, EXISTS, True, False)
        self.db.delete(row)

    def _add(self, row: Base, name: str, before: Any, after: Any) -> None:
        self.fields.append(FieldChange(TYPE_NAMES[type(row)], _row_id(row), name, before, after))

    def as_json(self, target_type: str, target_id: UUID | str | None) -> Json | None:
        merged: dict[str, dict[str, Any]] = {}

        for change in self.fields:
            own = change.row_type == target_type and change.row_id == str(target_id)
            name = change.name if own else f"{change.row_type}:{change.row_id}.{change.name}"
            entry = merged.setdefault(name, {"before": change.before, "after": change.after})
            # The same field twice in one decision: from the first value to the last.
            entry["after"] = change.after

        kept = {name: entry for name, entry in merged.items() if entry["before"] != entry["after"]}
        data: Json = to_jsonable_python(kept)

        return data or None


@dataclass(frozen=True)
class Part:
    """One item of a decision about several items; its own line below the event."""

    target_type: str
    target_id: UUID | str
    target_label: str | None
    summary: str
    changes: ChangeSet


def save_event(
    db: Session,
    *,
    actor: Actor,
    action: str,
    target_type: str,
    target_id: UUID | str | None,
    target_label: str | None,
    summary: str,
    changes: ChangeSet | None = None,
    parts: Iterable[Part] = (),
) -> ActivityEvent:
    """One event per decision. With a single part, that part is the event."""
    parts = list(parts)

    if len(parts) == 1 and (changes is None or not changes.fields):
        only = parts[0]
        parts = []
        target_type, target_id, target_label = only.target_type, only.target_id, only.target_label
        summary, changes = only.summary, only.changes

    event = record(
        db,
        actor=actor,
        action=action,
        target_type=target_type,
        target_id=target_id,
        target_label=target_label,
        summary=summary,
        changes=changes.as_json(target_type, target_id) if changes else None,
        source=EVENT_SOURCE,
    )

    for part in parts:
        record(
            db,
            actor=actor,
            action=action,
            target_type=part.target_type,
            target_id=part.target_id,
            target_label=part.target_label,
            summary=part.summary,
            changes=part.changes.as_json(part.target_type, part.target_id),
            source=EVENT_SOURCE,
            parent_event_id=event.id,
        )

    return event


# ---------------------------------------------------------------- undo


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

            # Undoing the creation of a game that later corrections use would leave those without a game.
            if isinstance(row, Game) and field_name == ACTIVE and _used_elsewhere(db, row, event):
                values[name] = "in use"

    return values


def restore_values(db: Session, event: ActivityEvent, values: Mapping[str, Any]) -> None:
    """Puts the values back. What follows from them is worked out once, just before the commit."""
    lock_library(db)

    for name, value in values.items():
        row_type, row_id, field_name = _parse(event, name)
        row = _find(db, row_type, row_id)

        if field_name == EXISTS:
            if value and row is None and row_type == "dismissed_suggestion":
                db.add(DismissedSuggestion(key=row_id))
            elif not value and row is not None:
                db.delete(row)
        elif row is not None:
            write_field(db, row, field_name, _from_json(row, field_name, value))

    db.flush()

    if not db.info.get("games_refresh_planned"):
        db.info["games_refresh_planned"] = True
        orm_events.listen(db, "before_commit", _refresh_before_commit, once=True)


def _refresh_before_commit(db: Session) -> None:
    db.info.pop("games_refresh_planned", None)
    refresh_library(db)


def read_field(row: Base, name: str) -> Any:
    if name == ACTIVE:
        return getattr(row, INACTIVE_COLUMNS[type(row)]) is None

    return getattr(row, name)


def write_field(db: Session, row: Base, name: str, value: Any) -> None:
    if name == ACTIVE:
        setattr(row, INACTIVE_COLUMNS[type(row)], None if value else clock.now())
    elif isinstance(row, Rendition) and name == "recording_id":
        place_rendition(row, value)
    else:
        setattr(row, name, value)

        if isinstance(row, Game) and name == "title":
            row.title_key = name_key(value)


def place_rendition(rendition: Rendition, recording_id: UUID) -> None:
    """Shows this content under a recording. Under its own it is the original again, at offset 0."""
    home_id = rendition.home_recording_id or rendition.recording_id
    rendition.recording_id = recording_id

    if recording_id == home_id:
        rendition.home_recording_id = None
        rendition.role = "original"
        rendition.offset_ms = 0
        rendition.alignment = "verified"
    else:
        rendition.home_recording_id = home_id
        rendition.role = "copy"
        rendition.offset_ms = None
        rendition.alignment = "unverified"

    rendition.evidence = None


def _used_elsewhere(db: Session, game: Game, event: ActivityEvent) -> bool:
    """Whether an active correction refers to the game that is not part of this decision."""
    parts = db.scalars(select(ActivityEvent).where(ActivityEvent.parent_event_id == event.id))
    own_rules = {
        row_id
        for item in (event, *parts)
        for row_type, row_id, _ in (_parse(item, name) for name in item.changes or {})
        if row_type == "game_rule"
    }
    rules = db.scalars(select(GameRule.id).where(GameRule.game_id == game.id, GameRule.revoked_at.is_(None)))

    return any(str(rule_id) not in own_rules for rule_id in rules)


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


def _row_id(row: Base) -> str:
    return row.key if isinstance(row, DismissedSuggestion) else str(getattr(row, "id"))  # noqa: B009


def _from_json(row: Base, name: str, value: Any) -> Any:
    if value is None or name == ACTIVE:
        return value

    python_type = type(row).__table__.columns[name].type.python_type

    if python_type is UUID:
        return UUID(value)

    if python_type is datetime:
        return datetime.fromisoformat(value)

    return value
