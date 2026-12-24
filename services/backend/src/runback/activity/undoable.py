"""Which lines of a page can be undone now, for all of them at once.

It follows the rules of `undo.plan`, which the undo itself uses, but reads the present values of all lines
together: a page would otherwise ask the database something for every part of every line.
"""

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from typing import Any
from uuid import UUID

from pydantic_core import to_jsonable_python
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity import undo
from runback.activity.models import CARRIED_OUT, ActivityEvent
from runback.activity.service import OWNER
from runback.core.db import Json
from runback.games.changes import ACTIVE, EXISTS, ROW_TYPES, read_field
from runback.games.models import DismissedSuggestion

# The most ids in one query.
IDS_AT_ONCE = 5_000

# By type and id.
type Rows = Mapping[tuple[str, str], Any]


def undoable_ids(db: Session, events: Sequence[ActivityEvent]) -> set[UUID]:
    pending = _still_to_undo(db, [event for event in events if event.outcome in CARRIED_OUT])
    changes = {event_id: items for event_id, items in pending.items() if undo.refusal(items, OWNER) is None}

    if not changes:
        return set()

    all_items = list({item.id: item for items in changes.values() for item in items}.values())
    present_values = _present_values(db, all_items)
    later = undo.standing_changes(db, undo.first_changed_at(all_items))
    found = set()

    for event_id, items in changes.items():
        if any(item.id not in present_values for item in items):
            continue

        own_ids = {item.id for item in items}
        changed_later = {
            key
            for key, moment in undo.first_changed_at(items).items()
            if any(change > moment and change[1] not in own_ids for change in later.get(key, []))
        }

        if undo.compare(items, present_values, changed_later).available:
            found.add(event_id)

    return found


def _still_to_undo(db: Session, events: Sequence[ActivityEvent]) -> dict[UUID, list[ActivityEvent]]:
    """Per event the changes that its undo has to reverse, oldest first. Without those that have none."""
    parts: dict[UUID, list[ActivityEvent]] = defaultdict(list)
    part = ActivityEvent
    # A task without changes of its own only groups its parts.
    possible = [event for event in events if undo.has_handler(event) or not event.changes]
    possible_ids = [event.id for event in possible]
    with_other_parts = set(
        db.scalars(
            select(part.parent_event_id)
            .where(
                part.parent_event_id.in_(possible_ids),
                part.outcome.in_(CARRIED_OUT),
                undo.without_handler(part),
            )
            .distinct()
        )
        if possible_ids
        else ()
    )
    possible = [event for event in possible if event.id not in with_other_parts]
    query = (
        select(part)
        .where(part.parent_event_id.in_([event.id for event in possible]), part.outcome.in_(CARRIED_OUT))
        .order_by(part.occurred_at, part.id)
    )

    for item in db.scalars(query) if possible else ():
        assert item.parent_event_id is not None
        parts[item.parent_event_id].append(item)

    items_of = {
        event.id: [event, *parts[event.id]] if event.changes else parts[event.id] for event in possible
    }
    every_item = [item for items in items_of.values() for item in items]
    undone = undo.reversed_ids(db, every_item)
    undone_as_a_whole = undo.ids_with_undo(db, [event.id for event in possible])

    return {
        event_id: pending
        for event_id, items in items_of.items()
        if event_id not in undone_as_a_whole
        and (pending := [item for item in items if item.id not in undone])
    }


# ---------------------------------------------------------------- the present values


def _present_values(db: Session, items: Sequence[ActivityEvent]) -> dict[UUID, Json]:
    """What the changed fields hold now, by event. Without the events of which a row is gone."""
    fields = {
        item.id: {name: undo.changed_field(item, name) for name in item.changes or {}} for item in items
    }
    together = {item_id for item_id, names in fields.items() if _can_be_read_together(names.values())}
    rows = _load_rows(db, [key for item_id in together for key in fields[item_id].values()])
    found: dict[UUID, Json] = {}

    for item in items:
        values = _values(fields[item.id], rows) if item.id in together else undo.present_values(db, item)

        if values is not None:
            found[item.id] = to_jsonable_python(dict(values))

    return found


def _can_be_read_together(fields: Collection[undo.ChangedField]) -> bool:
    """A decision that made a game asks more: whether anything newer needs that game. There is one at most."""
    return all(
        row_type in ROW_TYPES and row_id is not None and (row_type, name) != ("game", ACTIVE)
        for row_type, row_id, name in fields
    )


def _load_rows(db: Session, fields: Sequence[undo.ChangedField]) -> Rows:
    ids: dict[str, set[str]] = defaultdict(set)

    for row_type, row_id, _ in fields:
        if row_id is not None:
            ids[row_type].add(row_id)

    rows: dict[tuple[str, str], Any] = {}

    for row_type, wanted in ids.items():
        model: Any = ROW_TYPES[row_type]
        key = model.key if model is DismissedSuggestion else model.id
        values: list[Any] = (
            sorted(wanted) if model is DismissedSuggestion else [UUID(item) for item in wanted]
        )

        for start in range(0, len(values), IDS_AT_ONCE):
            some = values[start : start + IDS_AT_ONCE]
            query = select(model).where(key.in_(some)).execution_options(populate_existing=True)

            for row in db.scalars(query):
                rows[row_type, str(getattr(row, key.key))] = row

    return rows


def _values(fields: Mapping[str, undo.ChangedField], rows: Rows) -> Json | None:
    values: Json = {}

    for name, (row_type, row_id, field_name) in fields.items():
        row = rows.get((row_type, str(row_id)))

        if field_name == EXISTS:
            values[name] = row is not None
        elif row is None:
            return None
        else:
            values[name] = read_field(row, field_name)

    return values
