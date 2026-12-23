"""Reading history: the filtered, paginated list and one event with what belongs to it.

Without `parent_id` the list holds tasks: events that are not part of another one. A task is listed
when it, or one of its parts, matches all the filters.
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, and_, exists, func, or_, select, tuple_
from sqlalchemy.orm import Session, aliased

from runback.activity.models import ActivityEvent, Outcome
from runback.core.enums import ActorType
from runback.core.errors import InvalidRequest
from runback.core.pagination import decode_cursor, encode_cursor

SortOrder = Literal["newest", "oldest"]

# Parts shown with a task in the list; all of them are reached with `parent_id`.
MATCHING_PARTS_PER_TASK = 20


@dataclass(frozen=True)
class Filters:
    from_date: date | None = None
    to_date: date | None = None
    target_type: str | None = None
    target_id: str | None = None
    actions: Sequence[str] = ()
    actors: Sequence[ActorType] = ()
    outcomes: Sequence[Outcome] = ()
    correlation_id: UUID | None = None
    search: str | None = None


def list_events(
    db: Session,
    filters: Filters,
    *,
    timezone: ZoneInfo,
    parent_id: UUID | None = None,
    sort: SortOrder = "newest",
    cursor: str | None = None,
    limit: int,
) -> tuple[list[ActivityEvent], str | None]:
    """One page, ordered by time and then id, so events of the same moment keep their place."""
    query = select(ActivityEvent)
    conditions = _conditions(ActivityEvent, filters, timezone)

    if parent_id is not None:
        query = query.where(ActivityEvent.parent_event_id == parent_id, *conditions)
    else:
        query = query.where(ActivityEvent.parent_event_id.is_(None))

        if conditions:
            part = aliased(ActivityEvent)
            part_matches = exists().where(
                part.parent_event_id == ActivityEvent.id, *_conditions(part, filters, timezone)
            )
            query = query.where(or_(and_(*conditions), part_matches))

    position = tuple_(ActivityEvent.occurred_at, ActivityEvent.id)

    if cursor is not None:
        last = tuple_(*_read_cursor(cursor, sort))
        query = query.where(position < last if sort == "newest" else position > last)

    if sort == "newest":
        query = query.order_by(ActivityEvent.occurred_at.desc(), ActivityEvent.id.desc())
    else:
        query = query.order_by(ActivityEvent.occurred_at, ActivityEvent.id)

    # One more than asked for tells whether there is a next page.
    events = list(db.scalars(query.limit(limit + 1)))

    if len(events) <= limit:
        return events, None

    events = events[:limit]
    next_cursor = encode_cursor([events[-1].occurred_at.isoformat(), str(events[-1].id), sort])

    return events, next_cursor


def matching_parts(
    db: Session, task_ids: Sequence[UUID], filters: Filters, *, timezone: ZoneInfo
) -> dict[UUID, list[ActivityEvent]]:
    """The first parts of each task that match the filters; nothing when there is no filter."""
    conditions = _conditions(ActivityEvent, filters, timezone)
    parts: dict[UUID, list[ActivityEvent]] = defaultdict(list)

    if not conditions or not task_ids:
        return parts

    number = func.row_number().over(
        partition_by=ActivityEvent.parent_event_id,
        order_by=(ActivityEvent.occurred_at, ActivityEvent.id),
    )
    numbered = (
        select(ActivityEvent.id, number.label("number"))
        .where(ActivityEvent.parent_event_id.in_(task_ids), *conditions)
        .subquery()
    )
    query = (
        select(ActivityEvent)
        .join(numbered, numbered.c.id == ActivityEvent.id)
        .where(numbered.c.number <= MATCHING_PARTS_PER_TASK)
        .order_by(ActivityEvent.occurred_at, ActivityEvent.id)
    )

    for event in db.scalars(query):
        assert event.parent_event_id is not None
        parts[event.parent_event_id].append(event)

    return parts


def part_counts(db: Session, event_ids: Sequence[UUID]) -> dict[UUID, int]:
    query = (
        select(ActivityEvent.parent_event_id, func.count())
        .where(ActivityEvent.parent_event_id.in_(event_ids))
        .group_by(ActivityEvent.parent_event_id)
    )

    return {parent_id: count for parent_id, count in db.execute(query) if parent_id is not None}


def corrections_of(db: Session, event_ids: Sequence[UUID]) -> dict[UUID, list[ActivityEvent]]:
    """The later events that correct or undo each of these, oldest first."""
    query = (
        select(ActivityEvent)
        .where(ActivityEvent.corrects_event_id.in_(event_ids))
        .order_by(ActivityEvent.occurred_at, ActivityEvent.id)
    )
    corrections: dict[UUID, list[ActivityEvent]] = defaultdict(list)

    for event in db.scalars(query):
        assert event.corrects_event_id is not None
        corrections[event.corrects_event_id].append(event)

    return corrections


def _conditions(
    event: type[ActivityEvent], filters: Filters, timezone: ZoneInfo
) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []

    # Days are the owner's days; stored times are UTC.
    if filters.from_date is not None:
        conditions.append(event.occurred_at >= _start_of_day(filters.from_date, timezone))

    if filters.to_date is not None:
        next_day = filters.to_date + timedelta(days=1)
        conditions.append(event.occurred_at < _start_of_day(next_day, timezone))

    if filters.target_type is not None:
        conditions.append(event.target_type == _clean(filters.target_type))

    if filters.target_id is not None:
        conditions.append(event.target_id == _clean(filters.target_id))

    # `game` also finds `game.renamed`.
    if filters.actions:
        names = [_clean(action) for action in filters.actions]
        conditions.append(
            or_(
                event.action.in_(names),
                *(event.action.startswith(f"{name}.", autoescape=True) for name in names),
            )
        )

    if filters.actors:
        conditions.append(event.actor_type.in_(filters.actors))

    if filters.outcomes:
        conditions.append(event.outcome.in_(filters.outcomes))

    if filters.correlation_id is not None:
        conditions.append(event.correlation_id == filters.correlation_id)

    words = _clean(filters.search or "").strip()

    if words:
        conditions.append(_contains(event, words))

    return conditions


def _contains(event: type[ActivityEvent], words: str) -> ColumnElement[bool]:
    escaped = words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = func.unaccent(f"%{escaped}%")
    columns: list[Any] = [event.summary, event.target_label, event.action]

    return or_(*(func.unaccent(column).ilike(pattern, escape="\\") for column in columns))


def _clean(value: str) -> str:
    # PostgreSQL text cannot hold a NUL, and no stored value has one.
    return value.replace("\x00", "")


def _start_of_day(day: date, timezone: ZoneInfo) -> datetime:
    return datetime.combine(day, time.min, tzinfo=timezone)


def _read_cursor(cursor: str, sort: SortOrder) -> tuple[datetime, UUID]:
    occurred_at, event_id, cursor_sort = decode_cursor(cursor, length=3)
    invalid = InvalidRequest("This page link is no longer valid. Open the list again.", code="invalid_cursor")

    if cursor_sort != sort or not isinstance(occurred_at, str) or not isinstance(event_id, str):
        raise invalid

    try:
        moment = datetime.fromisoformat(occurred_at)
        identifier = UUID(event_id)
    except ValueError as error:
        raise invalid from error

    if moment.tzinfo is None:
        raise invalid

    return moment, identifier
