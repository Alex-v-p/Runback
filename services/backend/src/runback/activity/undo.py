"""Undoing a change: the contract other features register with.

A feature makes one of its actions undoable in three steps, in its `service.py`:

1. Record the change as `changes={"field": {"before": x, "after": y}, ...}`. Things that are not a
   field are written as one, for example `{"hidden": {"before": False, "after": True}}`. A field of
   another row than the event's target is named `recording:<id>.title`.
2. Write an `UndoHandler` for the action.
3. `undo.register(handler)` at import time of the module.

This module does the rest: it offers undo only while the same fields still hold the `after` values and
no newer change to them stands (other fields, and rescans, do not matter; there is no time limit). It
records the compensating event, which points to the original with `corrects_event_id`. A handler
records nothing itself.

A task with parts is undone as a whole or not at all; one part can also be undone by itself. So every
successful part needs field changes and a handler, otherwise the whole task cannot be undone. A task
without `changes` of its own only groups its parts: whatever it changed itself must be in its `changes`
or in a part.

A value that history could not keep exactly, because it held something like a password, is never
restored (`not_kept`). This includes innocent text such as "Secret: behind the waterfall": keeping
secrets out matters more than undo. While such a line is in a note, no edit of that note can be undone,
nor can a task that holds such an edit. The note itself is never changed by this.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from pydantic_core import to_jsonable_python
from sqlalchemy import ARRAY, Text, and_, func, literal, or_, select, tuple_
from sqlalchemy.orm import Session, aliased

from runback.activity.models import ActivityEvent
from runback.activity.safety import NOT_KEPT
from runback.activity.service import Actor, find_by_idempotency_key, record
from runback.core.db import Json
from runback.core.enums import ActorType
from runback.core.errors import Conflict, NotFound

REASONS = {
    "not_reversible": "This change cannot be undone here.",
    "not_successful": "This change did not happen, so there is nothing to undo.",
    "not_allowed": "Only the owner can undo this change.",
    "already_undone": "This change was undone already.",
    "not_kept": "The earlier text was not kept in history because it looked like it held a password.",
    "target_gone": "The item this change was made to is no longer there.",
    "changed_since": "This was changed again afterwards. Undo the newer change first.",
}


class ReadCurrent(Protocol):
    """Returns the present values of the target's fields, or None when the target is gone.

    With `lock` it must lock what it reads (`SELECT ... FOR UPDATE`), so that nothing changes between
    this check and `restore`. Without `lock` it only serves a preview and must not lock anything.
    """

    def __call__(self, db: Session, event: ActivityEvent, *, lock: bool) -> Mapping[str, Any] | None: ...


@dataclass(frozen=True)
class UndoHandler:
    action: str
    current: ReadCurrent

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


UNDO_KEY_PREFIX = "undo:"

# The type and id of a row, and the name of one of its fields.
type ChangedField = tuple[str, str | None, str]

_handlers: dict[str, UndoHandler] = {}


def register(handler: UndoHandler) -> None:
    existing = _handlers.get(handler.action)

    if existing is not None and existing != handler:
        raise ValueError(f"Another undo handler is registered for {handler.action}")

    _handlers[handler.action] = handler


def changed_field(event: ActivityEvent, name: str) -> ChangedField:
    """The row and field that a name in `changes` is about. `recording:<id>.title` is a field of that row;
    a name without a row belongs to the event's own target.
    """
    row, separator, field_name = name.rpartition(".")

    if not separator or ":" not in row:
        return event.target_type, event.target_id, name

    row_type, _, row_id = row.partition(":")

    return row_type, row_id, field_name


def plan(db: Session, event: ActivityEvent, actor: Actor, *, lock: bool = False) -> UndoPlan:
    """Says whether `actor` may undo this now, and what it would change. Only `undo` needs the lock."""
    if event.outcome != "succeeded":
        return UndoPlan("not_successful")

    if find_by_idempotency_key(db, _key(event)) is not None:
        return UndoPlan("already_undone")

    query = (
        select(ActivityEvent)
        .where(ActivityEvent.parent_event_id == event.id, ActivityEvent.outcome == "succeeded")
        .order_by(ActivityEvent.occurred_at, ActivityEvent.id)
    )
    parts = list(db.scalars(query))
    candidates = [event, *parts] if event.changes else parts
    undone = _undone_ids(db, candidates)
    pending = [item for item in candidates if item.id not in undone]

    if not pending:
        return UndoPlan("already_undone" if candidates else "not_reversible")

    steps: list[UndoStep] = []
    # What earlier steps of this plan put back. Per row and field, because parts with different targets can
    # change the same row.
    restored_so_far: dict[ChangedField, Any] = {}

    for item in reversed(pending):
        handler = _handlers.get(item.action)

        if handler is None or not _is_field_changes(item.changes):
            return UndoPlan("not_reversible")

        if actor.type not in handler.performers:
            return UndoPlan("not_allowed")

        if any(NOT_KEPT in change for change in (item.changes or {}).values()):
            return UndoPlan("not_kept")

    for item in reversed(pending):
        present = _handlers[item.action].current(db, item, lock=lock)

        if present is None:
            return UndoPlan("target_gone")

        changes = item.changes or {}
        fields = {name: changed_field(item, name) for name in changes}
        values = to_jsonable_python(dict(present))
        values.update({name: restored_so_far[key] for name, key in fields.items() if key in restored_so_far})

        if any(name not in values or values[name] != change["after"] for name, change in changes.items()):
            return UndoPlan("changed_since")

        restored = {name: change["before"] for name, change in changes.items()}
        effect = {name: {"before": values[name], "after": restored[name]} for name in changes}
        steps.append(UndoStep(item, effect, restored))
        restored_so_far.update({fields[name]: value for name, value in restored.items()})

    # After the rows are locked, so a change that was being saved meanwhile is seen as well.
    if _has_newer_change(db, pending):
        return UndoPlan("changed_since")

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

    outline = plan(db, event, actor, lock=True)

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
    return f"{UNDO_KEY_PREFIX}{event.id}"


def _undone_ids(db: Session, events: Sequence[ActivityEvent]) -> set[UUID]:
    ids_by_key = {_key(event): event.id for event in events}
    query = select(ActivityEvent.idempotency_key).where(ActivityEvent.idempotency_key.in_(ids_by_key))

    return {ids_by_key[key] for key in db.scalars(query) if key is not None}


def _has_newer_change(db: Session, events: Sequence[ActivityEvent]) -> bool:
    """Whether a later change to the same fields of the same rows still stands.

    Comparing values is not enough: after A to B, back to A, and to B again, the value fits the first
    change, but undoing that one would revert the owner's latest decision. A later change that was
    undone does not count, and neither does the entry that undid it.
    """
    changed_at: dict[ChangedField, tuple[datetime, UUID]] = {}

    for event in events:
        for name in event.changes or {}:
            key = changed_field(event, name)
            moment = (event.occurred_at, event.id)
            changed_at[key] = min(changed_at.get(key, moment), moment)

    row_types = {row_type for row_type, _, _ in changed_at}
    row_ids = {row_id for _, row_id, _ in changed_at if row_id is not None}
    own_names = {name for _, _, name in changed_at}
    names_with_row = {f"{row_type}:{row_id}.{name}" for row_type, row_id, name in changed_at}

    later = aliased(ActivityEvent)
    undoing = aliased(ActivityEvent)
    was_undone = (
        select(undoing.id).where(undoing.idempotency_key == func.concat(UNDO_KEY_PREFIX, later.id)).exists()
    )
    undoes_another = and_(
        later.corrects_event_id.is_not(None),
        later.idempotency_key == func.concat(UNDO_KEY_PREFIX, later.corrects_event_id),
    )
    # A superset: which row a name belongs to is compared below.
    query = select(later).where(
        later.id.not_in([event.id for event in events]),
        later.outcome == "succeeded",
        tuple_(later.occurred_at, later.id) > min(changed_at.values()),
        or_(
            later.changes.has_any(literal(sorted(names_with_row), ARRAY(Text))),
            and_(
                later.target_type.in_(row_types),
                or_(later.target_id.in_(row_ids), later.target_id.is_(None)),
                later.changes.has_any(literal(sorted(own_names), ARRAY(Text))),
            ),
        ),
        func.coalesce(undoes_another, False).is_(False),
        ~was_undone,
    )

    for item in db.scalars(query):
        for name in item.changes or {}:
            moment_changed = changed_at.get(changed_field(item, name))

            if moment_changed is not None and (item.occurred_at, item.id) > moment_changed:
                return True

    return False


def _is_field_changes(changes: Json | None) -> bool:
    return (
        changes is not None
        and bool(changes)
        and all(
            isinstance(change, dict) and set(change) - {NOT_KEPT} == {"before", "after"}
            for change in changes.values()
        )
    )
