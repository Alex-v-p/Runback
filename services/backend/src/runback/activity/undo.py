"""Undoing a change: the contract other features register with.

A feature makes one of its actions undoable in three steps, in its `service.py`:

1. Record the change as `changes={"field": {"before": x, "after": y}, ...}`. Things that are not a
   field are written as one, for example `{"hidden": {"before": False, "after": True}}`.
2. Write an `UndoHandler` for the action.
3. `undo.register(handler)` at import time of the module.

This module does the rest: it offers undo only while the same fields still hold the `after` values
(other fields, and rescans, do not matter; there is no time limit), and records the compensating
event, which points to the original with `corrects_event_id`. A handler records nothing itself.

A task with parts is undone as a whole or not at all; one part can also be undone by itself.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from pydantic_core import to_jsonable_python
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.activity.service import Actor, find_by_idempotency_key, record
from runback.core.db import Json
from runback.core.enums import ActorType
from runback.core.errors import Conflict, NotFound

REASONS = {
    "not_reversible": "This change cannot be undone here.",
    "not_successful": "This change did not happen, so there is nothing to undo.",
    "not_allowed": "Only the owner can undo this change.",
    "already_undone": "This change was undone already.",
    "target_gone": "The item this change was made to is no longer there.",
    "changed_since": "This was changed again afterwards. Undo the newer change first.",
}


@dataclass(frozen=True)
class UndoHandler:
    action: str

    # The present values of the target's fields, or None when the target is gone. It must lock what
    # it reads (`SELECT ... FOR UPDATE`), so that nothing changes between this check and `restore`.
    current: Callable[[Session, ActivityEvent], Mapping[str, Any] | None]

    # Puts these field values back. The values are JSON: ids and times arrive as strings.
    restore: Callable[[Session, ActivityEvent, Mapping[str, Any]], None]

    # Who may perform the undo.
    performers: frozenset[ActorType] = frozenset({"owner"})


@dataclass(frozen=True)
class UndoStep:
    """One event to reverse. `changes` shows the effect: from the present value to the restored one."""

    event: ActivityEvent
    changes: Json
    restored: Json


@dataclass(frozen=True)
class UndoPlan:
    # None when the undo is possible; otherwise a key of `REASONS`.
    reason: str | None = None
    # In the order they are applied: the newest part first.
    steps: list[UndoStep] = field(default_factory=list)

    @property
    def available(self) -> bool:
        return self.reason is None

    @property
    def detail(self) -> str | None:
        return None if self.reason is None else REASONS[self.reason]


_handlers: dict[str, UndoHandler] = {}


def register(handler: UndoHandler) -> None:
    existing = _handlers.get(handler.action)

    if existing is not None and existing != handler:
        raise ValueError(f"Another undo handler is registered for {handler.action}")

    _handlers[handler.action] = handler


def plan(db: Session, event: ActivityEvent, actor: Actor) -> UndoPlan:
    """Says whether `actor` may undo this now, and what it would change."""
    if event.outcome != "succeeded":
        return UndoPlan("not_successful")

    if find_by_idempotency_key(db, _key(event)) is not None:
        return UndoPlan("already_undone")

    query = (
        select(ActivityEvent)
        .where(ActivityEvent.parent_event_id == event.id, ActivityEvent.outcome == "succeeded")
        .order_by(ActivityEvent.occurred_at, ActivityEvent.id)
    )
    parts = [part for part in db.scalars(query) if part.changes]
    candidates = [event, *parts] if event.changes else parts
    pending = [item for item in candidates if find_by_idempotency_key(db, _key(item)) is None]

    if not pending:
        return UndoPlan("already_undone" if candidates else "not_reversible")

    steps: list[UndoStep] = []
    # What earlier steps of this plan put back, per target and field.
    restored_so_far: dict[tuple[str, str | None], Json] = {}

    for item in reversed(pending):
        handler = _handlers.get(item.action)

        if handler is None or not _is_field_changes(item.changes):
            return UndoPlan("not_reversible")

        if actor.type not in handler.performers:
            return UndoPlan("not_allowed")

        present = handler.current(db, item)

        if present is None:
            return UndoPlan("target_gone")

        overlay = restored_so_far.setdefault((item.target_type, item.target_id), {})
        values = {**to_jsonable_python(dict(present)), **overlay}
        changes = item.changes or {}

        if any(name not in values or values[name] != change["after"] for name, change in changes.items()):
            return UndoPlan("changed_since")

        restored = {name: change["before"] for name, change in changes.items()}
        effect = {name: {"before": values[name], "after": restored[name]} for name in changes}
        steps.append(UndoStep(item, effect, restored))
        overlay.update(restored)

    return UndoPlan(steps=steps)


def undo(db: Session, event_id: UUID, *, actor: Actor, source: str) -> ActivityEvent:
    """Reverses the change and returns the compensating event. Asking again returns the same one."""
    event = db.get(ActivityEvent, event_id)

    if event is None:
        raise NotFound("This history entry does not exist.")

    # A task and its parts share one lock, held until commit: a second request waits, then finds
    # the compensating event of the first.
    lock_name = f"runback.undo:{event.parent_event_id or event.id}"
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0))))

    earlier = find_by_idempotency_key(db, _key(event))

    if earlier is not None:
        return earlier

    outline = plan(db, event, actor)

    if outline.reason is not None:
        raise Conflict(REASONS[outline.reason], code=f"undo_{outline.reason}")

    for step in outline.steps:
        _handlers[step.event.action].restore(db, step.event, step.restored)

    own_step = next((step for step in outline.steps if step.event.id == event.id), None)
    compensation = _record_compensation(db, event, own_step, actor=actor, source=source)

    for step in outline.steps:
        if step.event.id != event.id:
            _record_compensation(
                db, step.event, step, actor=actor, source=source, parent_event_id=compensation.id
            )

    return compensation


def _record_compensation(
    db: Session,
    original: ActivityEvent,
    step: UndoStep | None,
    *,
    actor: Actor,
    source: str,
    parent_event_id: UUID | None = None,
) -> ActivityEvent:
    return record(
        db,
        actor=actor,
        action=f"{original.action}.undone",
        target_type=original.target_type,
        target_id=original.target_id,
        target_label=original.target_label,
        summary=f"Undone: {original.summary}",
        changes=None if step is None else step.changes,
        source=source,
        idempotency_key=_key(original),
        parent_event_id=parent_event_id,
        corrects_event_id=original.id,
    )


def _key(event: ActivityEvent) -> str:
    return f"undo:{event.id}"


def _is_field_changes(changes: Json | None) -> bool:
    return (
        changes is not None
        and bool(changes)
        and all(
            isinstance(change, dict) and set(change) == {"before", "after"} for change in changes.values()
        )
    )
