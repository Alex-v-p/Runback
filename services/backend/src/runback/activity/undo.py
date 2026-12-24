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

Some fields never stand in the way, such as the place of a recording in a playthrough: `gives_way` names
them. When one changed since, it keeps its present value and the rest is undone. History then only says
what was really put back: `restore` returns that when it differs from the plan. A part of which nothing
was put back is tried again when the whole task is undone.

A name in `changes` can also be a note that only helps `restore`. `is_note` names those: they are not
compared with anything and always stay in the step.

A task with parts is undone as a whole or not at all; one part can also be undone by itself. So every
successful part needs field changes and a handler, otherwise the whole task cannot be undone. A task
without `changes` of its own only groups its parts: whatever it changed itself must be in its `changes`
or in a part.

A value that history could not keep exactly, because it held something like a password, is never
restored (`not_kept`). This includes innocent text such as "Secret: behind the waterfall": keeping
secrets out matters more than undo. While such a line is in a note, no edit of that note can be undone,
nor can a task that holds such an edit. The note itself is never changed by this.
"""

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from pydantic_core import to_jsonable_python
from sqlalchemy import ARRAY, ColumnElement, Text, and_, func, literal, or_, select, tuple_
from sqlalchemy.orm import Session, aliased

from runback.activity.models import CARRIED_OUT, ActivityEvent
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
class UndoStep:
    """One event to reverse. `changes` shows the effect: from the present value to the restored one."""

    event: ActivityEvent
    changes: Json
    # Added to the summary when this is one part of what is undone.
    note: str = ""

    @property
    def restored(self) -> Json:
        """The values to put back. They are JSON: ids and times are strings."""
        return {name: change["after"] for name, change in self.changes.items()}


@dataclass(frozen=True)
class Restored:
    """What an undo really did, for a handler that may do less or more than its steps ask."""

    # Every event that was reversed, with only the changes that were made.
    steps: list[UndoStep]
    # What had to follow and belongs to none of the steps, as field changes.
    other_changes: Json = field(default_factory=dict)
    # Recordings that were in a playthrough before the undone change and are not in it now.
    recordings_not_back: int | None = None
    # Added to the summary.
    note: str = ""


class Restore(Protocol):
    """Puts the values of all steps back, in the order given. `event` is the one that the owner undoes.

    Returns None when it did exactly what the steps say.
    """

    def __call__(self, db: Session, event: ActivityEvent, steps: Sequence[UndoStep]) -> Restored | None: ...


def _never(_event: ActivityEvent, _name: str) -> bool:
    return False


@dataclass(frozen=True)
class UndoHandler:
    action: str
    current: ReadCurrent
    restore: Restore

    # Whether this field of the event keeps its present value when it changed since, instead of
    # standing in the way of the undo.
    gives_way: Callable[[ActivityEvent, str], bool] = _never

    # Whether this is a note for `restore` instead of a field.
    is_note: Callable[[ActivityEvent, str], bool] = _never

    # Who may perform the undo.
    performers: frozenset[ActorType] = frozenset({"owner"})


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

# In the changes of the entry that records an undo: `Restored.recordings_not_back`.
NOT_BACK = "recordings_not_back"

# The type and id of a row, and the name of one of its fields.
type ChangedField = tuple[str, str | None, str]
# When an event happened, and its id for events of the same time.
type Moment = tuple[datetime, UUID]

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
    if event.outcome not in CARRIED_OUT:
        return UndoPlan("not_successful")

    if find_by_idempotency_key(db, _key(event)) is not None:
        return UndoPlan("already_undone")

    query = (
        select(ActivityEvent)
        .where(ActivityEvent.parent_event_id == event.id, ActivityEvent.outcome.in_(CARRIED_OUT))
        .order_by(ActivityEvent.occurred_at, ActivityEvent.id)
    )
    parts = list(db.scalars(query))
    candidates = [event, *parts] if event.changes else parts
    undone = reversed_ids(db, candidates)
    pending = [item for item in candidates if item.id not in undone]

    if not pending:
        return UndoPlan("already_undone" if candidates else "not_reversible")

    reason = refusal(pending, actor)

    if reason is not None:
        return UndoPlan(reason)

    present_values: dict[UUID, Json] = {}

    for item in reversed(pending):
        present = _handlers[item.action].current(db, item, lock=lock)

        if present is None:
            return UndoPlan("target_gone")

        present_values[item.id] = to_jsonable_python(dict(present))

    # After the rows are locked, so a change that was being saved meanwhile is seen as well.
    return compare(pending, present_values, _changed_after(db, pending))


def refusal(pending: Sequence[ActivityEvent], actor: Actor) -> str | None:
    """Why these changes can't be undone whatever holds now, as a key of `REASONS`."""
    for item in reversed(pending):
        handler = _handlers.get(item.action)

        if handler is None or not _is_field_changes(item.changes):
            return "not_reversible"

        if actor.type not in handler.performers:
            return "not_allowed"

        if any(NOT_KEPT in change for change in (item.changes or {}).values()):
            return "not_kept"

    return None


def compare(
    pending: Sequence[ActivityEvent], present_values: Mapping[UUID, Json], changed_later: set[ChangedField]
) -> UndoPlan:
    """What undoing these events, oldest first, puts back. `changed_later` gets the fields that give way."""
    steps: list[UndoStep] = []
    # What earlier steps of this plan put back. Per row and field, because parts with different targets can
    # change the same row.
    restored_so_far: dict[ChangedField, Any] = {}

    for item in reversed(pending):
        values = present_values[item.id]
        effect: Json = {}

        for name, change in (item.changes or {}).items():
            if _handlers[item.action].is_note(item, name):
                effect[name] = {"before": change["after"], "after": change["before"]}
                continue

            key = changed_field(item, name)
            value = restored_so_far.get(key, values.get(name))

            if name not in values or value != change["after"] or key in changed_later:
                if not _handlers[item.action].gives_way(item, name):
                    return UndoPlan("changed_since")

                # Older parts of this task that changed it as well must leave it alone too.
                changed_later.add(key)
                continue

            effect[name] = {"before": value, "after": change["before"]}
            restored_so_far[key] = change["before"]

        steps.append(UndoStep(item, effect))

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

    restored = _restore(db, event, outline.steps)
    own_step = next((step for step in restored.steps if step.event.id == event.id), None)
    changes = {**restored.other_changes, **(own_step.changes if own_step else {})}

    if restored.recordings_not_back is not None:
        changes[NOT_BACK] = restored.recordings_not_back

    compensation = _record_compensation(
        db, event, changes, f"Undone: {event.summary}{restored.note}", actor=actor, source=source
    )

    for step in restored.steps:
        if step.event.id != event.id:
            outcome = "Undone" if step.changes else "Left as it is now"
            _record_compensation(
                db,
                step.event,
                step.changes,
                f"{outcome}: {step.event.summary}{step.note}",
                actor=actor,
                source=source,
                parent_event_id=compensation.id,
            )

    return compensation


def recordings_not_back(event: ActivityEvent) -> int | None:
    """For an entry that records an undo: how many recordings did not return to their playthrough."""
    number = (event.changes or {}).get(NOT_BACK)

    return number if isinstance(number, int) else None


def _restore(db: Session, event: ActivityEvent, steps: Sequence[UndoStep]) -> Restored:
    """Lets each handler put back its own steps, all at once."""
    steps_of: dict[Restore, list[UndoStep]] = {}

    for step in steps:
        steps_of.setdefault(_handlers[step.event.action].restore, []).append(step)

    results = [restore(db, event, own) or Restored(own) for restore, own in steps_of.items()]
    counts = [item.recordings_not_back for item in results if item.recordings_not_back is not None]

    return Restored(
        steps=[step for item in results for step in item.steps],
        other_changes={name: change for item in results for name, change in item.other_changes.items()},
        recordings_not_back=sum(counts) if counts else None,
        note="".join(item.note for item in results),
    )


def _record_compensation(
    db: Session,
    original: ActivityEvent,
    changes: Json,
    summary: str,
    *,
    actor: Actor,
    source: str,
    parent_event_id: UUID | None = None,
) -> ActivityEvent:
    key = _key(original)

    # A part that was undone by itself before, without effect.
    if find_by_idempotency_key(db, key) is not None:
        key = f"{key}:again"

    return record(
        db,
        actor=actor,
        action=f"{original.action}.undone",
        target_type=original.target_type,
        target_id=original.target_id,
        target_label=original.target_label,
        summary=summary,
        changes=changes or None,
        source=source,
        idempotency_key=key,
        parent_event_id=parent_event_id,
        corrects_event_id=original.id,
    )


def without_handler(event: type[ActivityEvent]) -> ColumnElement[bool]:
    return event.action.not_in(list(_handlers))


def has_handler(event: ActivityEvent) -> bool:
    return event.action in _handlers


def present_values(db: Session, event: ActivityEvent) -> Mapping[str, Any] | None:
    return _handlers[event.action].current(db, event, lock=False)


def ids_with_undo(db: Session, event_ids: Collection[UUID]) -> set[UUID]:
    """Those that have an entry of their own undo."""
    ids_by_key = {f"{UNDO_KEY_PREFIX}{event_id}": event_id for event_id in event_ids}
    query = select(ActivityEvent.idempotency_key).where(ActivityEvent.idempotency_key.in_(ids_by_key))

    return {ids_by_key[key] for key in db.scalars(query) if key is not None}


def _key(event: ActivityEvent) -> str:
    return f"{UNDO_KEY_PREFIX}{event.id}"


def reversed_ids(db: Session, events: Sequence[ActivityEvent]) -> set[UUID]:
    """The events that were undone, without those of which the undo put nothing back."""
    ids_by_key = {_key(event): event.id for event in events}
    query = select(ActivityEvent).where(ActivityEvent.idempotency_key.in_(ids_by_key))

    return {
        ids_by_key[undoing.idempotency_key]
        for undoing in db.scalars(query)
        if undoing.idempotency_key is not None and any(name != NOT_BACK for name in undoing.changes or {})
    }


def _changed_after(db: Session, events: Sequence[ActivityEvent]) -> set[ChangedField]:
    """The fields that these events changed and that a later change, which still stands, changed again."""
    return newer_changes(db, first_changed_at(events), except_for={event.id for event in events})


def first_changed_at(events: Sequence[ActivityEvent]) -> dict[ChangedField, Moment]:
    """When these events first changed each of their fields."""
    found: dict[ChangedField, Moment] = {}

    for event in events:
        for name in event.changes or {}:
            key = changed_field(event, name)
            moment = (event.occurred_at, event.id)
            found[key] = min(found.get(key, moment), moment)

    return found


def newer_changes(
    db: Session, changed_at: Mapping[ChangedField, Moment], *, except_for: Collection[UUID]
) -> set[ChangedField]:
    """Those of these fields that were changed after the given moment, by a change that still stands.

    Comparing values is not enough: after A to B, back to A, and to B again, the value fits the first
    change, but undoing that one would revert the owner's latest decision.
    """
    return {
        key
        for key, moments in standing_changes(db, changed_at).items()
        if any(event_id not in except_for for _, event_id in moments)
    }


def standing_changes(
    db: Session, changed_at: Mapping[ChangedField, Moment]
) -> dict[ChangedField, list[Moment]]:
    """Per field: every change after the given moment that still stands.

    A later change that was undone does not count, and neither does the entry that undid it. The same goes
    for the parts of both, which don't say it themselves in every feature.
    """
    if not changed_at:
        return {}

    row_types = {row_type for row_type, _, _ in changed_at}
    row_ids = {row_id for _, row_id, _ in changed_at if row_id is not None}
    own_names = {name for _, _, name in changed_at}
    names_with_row = {f"{row_type}:{row_id}.{name}" for row_type, row_id, name in changed_at}

    later = aliased(ActivityEvent)
    task = aliased(ActivityEvent)
    undoing = aliased(ActivityEvent)
    was_undone = (
        select(undoing.id)
        .where(
            undoing.idempotency_key.in_(
                [
                    func.concat(UNDO_KEY_PREFIX, later.id),
                    func.concat(UNDO_KEY_PREFIX, later.parent_event_id),
                ]
            )
        )
        .exists()
    )
    is_part_of_undo = (
        select(task.id)
        .where(task.id == later.parent_event_id, task.idempotency_key.startswith(UNDO_KEY_PREFIX))
        .exists()
    )
    undoes_another = later.idempotency_key.startswith(UNDO_KEY_PREFIX)
    own_target = later.target_type.in_(row_types)
    has_own_name = later.changes.has_any(literal(sorted(own_names), ARRAY(Text)))
    # A superset: which row a name belongs to is compared below.
    query = select(later).where(
        later.outcome.in_(CARRIED_OUT),
        tuple_(later.occurred_at, later.id) > min(changed_at.values()),
        or_(
            later.changes.has_any(literal(sorted(names_with_row), ARRAY(Text))),
            and_(own_target, later.target_id.in_(row_ids), has_own_name),
            and_(own_target, later.target_id.is_(None), has_own_name),
        ),
        func.coalesce(undoes_another, False).is_(False),
        ~was_undone,
        ~is_part_of_undo,
    )

    found: dict[ChangedField, list[Moment]] = {}

    for item in db.scalars(query):
        for name in item.changes or {}:
            key = changed_field(item, name)
            moment_changed = changed_at.get(key)

            if moment_changed is not None and (item.occurred_at, item.id) > moment_changed:
                found.setdefault(key, []).append((item.occurred_at, item.id))

    return found


def _is_field_changes(changes: Json | None) -> bool:
    return (
        changes is not None
        and bool(changes)
        and all(
            isinstance(change, dict) and set(change) - {NOT_KEPT} == {"before", "after"}
            for change in changes.values()
        )
    )
