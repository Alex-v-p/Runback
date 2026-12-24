"""Reading history: the filtered, paginated list and one event with what belongs to it.

Without `parent_id` the list holds tasks: events that are not part of another one. A task is listed
when it, or one of its parts, matches the filters.
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, Text, and_, case, cast, false, func, not_, or_, select, tuple_
from sqlalchemy.dialects.postgresql import JSONPATH
from sqlalchemy.orm import InstrumentedAttribute, Session, aliased

from runback.activity import about as about_thing
from runback.activity.models import ActivityEvent, Outcome
from runback.activity.words import RETIRED_ACTIONS, RETIRED_PREFIXES, Kind, actions_of
from runback.core.enums import ActorType
from runback.core.errors import InvalidRequest
from runback.core.pagination import decode_cursor, encode_cursor

SortOrder = Literal["newest", "oldest"]
# The labels of rule 89. "undone" also holds lines that were corrected later.
Result = Literal["done", "partly", "failed", "cancelled", "refused", "waiting", "undone"]

# Parts shown with a task in the list; all of them are reached with `parent_id`.
MATCHING_PARTS_PER_TASK = 20
MAX_SEARCH_WORDS = 10
MARK_KINDS = ("new-files", "check-up")
# Work the owner asked for. What answers one of these is its result, and not a line of its own.
ASKED_ACTIONS = ("media.preview_requested", "media.full_check_requested")

# The strings in a stored JSON value, without the ids among them.
TEXTS_IN_JSON = 'strict $.** ? (@.type() == "string" && !(@ like_regex "^[0-9a-f]{8}-[0-9a-f-]{27}$"))'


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
    kinds: Sequence[Kind] = ()
    results: Sequence[Result] = ()
    about: str | None = None

    @property
    def words(self) -> list[str]:
        return _clean(self.search or "").split()[:MAX_SEARCH_WORDS]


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
    query = select(ActivityEvent).where(*_listed(filters, timezone, parent_id))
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


def count_lines(
    db: Session, filters: Filters, *, timezone: ZoneInfo, after: ActivityEvent | None = None
) -> int:
    """How many lines fit; with `after`, only those that are newer than it."""
    query = select(func.count()).select_from(ActivityEvent).where(*_listed(filters, timezone, None))

    if after is not None:
        newest_seen = tuple_(after.occurred_at, after.id)
        query = query.where(tuple_(ActivityEvent.occurred_at, ActivityEvent.id) > newest_seen)

    return db.scalar(query) or 0


def cursors_around(event: ActivityEvent, timezone: ZoneInfo) -> tuple[str, str]:
    """The two ends of the list at the day of an entry: from that day back, and everything newer."""
    day = event.occurred_at.astimezone(timezone).date()
    next_day = _start_of_day(day + timedelta(days=1), timezone).isoformat()
    lowest_id = str(UUID(int=0))

    return (
        encode_cursor([next_day, lowest_id, "newest"]),
        encode_cursor([next_day, lowest_id, "oldest"]),
    )


def matching_parts(
    db: Session, task_ids: Sequence[UUID], filters: Filters, *, timezone: ZoneInfo
) -> dict[UUID, list[ActivityEvent]]:
    """The first parts of each task that match the filters; nothing when there is no filter."""
    conditions = _conditions(ActivityEvent, filters, timezone, words_of_one=False)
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


def parts_of(db: Session, task_ids: Sequence[UUID]) -> dict[UUID, list[ActivityEvent]]:
    query = (
        select(ActivityEvent)
        .where(ActivityEvent.parent_event_id.in_(task_ids))
        .order_by(ActivityEvent.occurred_at, ActivityEvent.id)
    )
    parts: dict[UUID, list[ActivityEvent]] = defaultdict(list)

    for event in db.scalars(query):
        assert event.parent_event_id is not None
        parts[event.parent_event_id].append(event)

    return parts


def corrections_of(db: Session, event_ids: Sequence[UUID]) -> dict[UUID, list[ActivityEvent]]:
    """The later events that correct or undo each of these, oldest first."""
    return _pointing_at(db, ActivityEvent.corrects_event_id, event_ids)


def answers_of(db: Session, event_ids: Sequence[UUID]) -> dict[UUID, list[ActivityEvent]]:
    """The answers, returns and results that name each of these, oldest first."""
    return _pointing_at(db, ActivityEvent.answers_event_id, event_ids)


def _pointing_at(
    db: Session, link: InstrumentedAttribute[UUID | None], event_ids: Sequence[UUID]
) -> dict[UUID, list[ActivityEvent]]:
    query = (
        select(ActivityEvent).where(link.in_(event_ids)).order_by(ActivityEvent.occurred_at, ActivityEvent.id)
    )
    found: dict[UUID, list[ActivityEvent]] = defaultdict(list)

    for event in db.scalars(query):
        found[getattr(event, link.key)].append(event)

    return found


def _listed(filters: Filters, timezone: ZoneInfo, parent_id: UUID | None) -> list[ColumnElement[bool]]:
    """Which events are lines of this list."""
    shown = [not_(_retired(ActivityEvent))]
    conditions = _conditions(ActivityEvent, filters, timezone)

    if parent_id is not None:
        return [ActivityEvent.parent_event_id == parent_id, *shown, *conditions]

    asked = aliased(ActivityEvent)
    is_result = (
        select(asked.id)
        .where(asked.id == ActivityEvent.answers_event_id, asked.action.in_(ASKED_ACTIONS))
        .exists()
    )
    shown += [ActivityEvent.parent_event_id.is_(None), not_(is_result)]

    if not conditions:
        return shown

    part = aliased(ActivityEvent)
    part_matches = (
        select(part.id)
        .where(
            part.parent_event_id == ActivityEvent.id,
            *_conditions(part, filters, timezone),
        )
        .exists()
    )

    return [*shown, or_(and_(*conditions), part_matches)]


def _retired(event: type[ActivityEvent]) -> ColumnElement[bool]:
    return or_(
        event.action.in_(RETIRED_ACTIONS),
        *(event.action.startswith(prefix, autoescape=True) for prefix in RETIRED_PREFIXES),
    )


def _conditions(
    event: type[ActivityEvent], filters: Filters, timezone: ZoneInfo, *, words_of_one: bool = True
) -> list[ColumnElement[bool]]:
    """Between filters all must fit; inside one filter one is enough.

    `words_of_one=False` picks the parts to show: one search word is enough for a part.
    """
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

    if filters.kinds:
        conditions.append(or_(*(_of_kind(event, kind) for kind in filters.kinds)))

    if filters.results:
        conditions.append(or_(*(_with_result(event, result) for result in filters.results)))

    if filters.about is not None:
        conditions.append(about_thing.condition(event, _clean(filters.about)))

    words = [_has_word(event, word) for word in filters.words]

    if words:
        conditions.append(and_(*words) if words_of_one else or_(*words))

    return conditions


def _of_kind(event: type[ActivityEvent], kind: Kind) -> ColumnElement[bool]:
    if kind in MARK_KINDS:
        return func.coalesce(event.marks.contains([kind]), false())

    # An undo has the kind of the change it belongs to.
    return func.regexp_replace(event.action, r"(\.undone)+$", "").in_(actions_of(kind))


def _with_result(event: type[ActivityEvent], result: Result) -> ColumnElement[bool]:
    later = aliased(ActivityEvent)
    answered = select(later.id).where(later.answers_event_id == event.id).exists()
    corrected = select(later.id).where(later.corrects_event_id == event.id).exists()
    part_failed = (
        select(later.id).where(later.parent_event_id == event.id, later.outcome == "failed").exists()
    )
    asked = event.action.in_(ASKED_ACTIONS)
    # Asked work ends as its latest result says: a try after a failure starts it again.
    latest_result = (
        select(later.outcome)
        .where(later.answers_event_id == event.id)
        .order_by(later.occurred_at.desc(), later.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    outcome = case((asked, func.coalesce(latest_result, event.outcome)), else_=event.outcome)

    match result:
        case "done":
            return or_(
                and_(outcome == "succeeded", not_(part_failed)),
                # A question or an absence that ended.
                and_(event.outcome == "pending", not_(asked), answered),
            )
        case "partly":
            return and_(event.outcome == "succeeded", part_failed)
        case "failed" | "cancelled":
            return outcome == result
        case "refused":
            return event.outcome == "rejected"
        case "waiting":
            return and_(outcome == "pending", or_(asked, not_(answered)))
        case "undone":
            return corrected


def _has_word(event: type[ActivityEvent], word: str) -> ColumnElement[bool]:
    escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = func.unaccent(f"%{escaped}%")
    texts = [
        event.summary,
        event.target_label,
        event.device_label,
        *(
            cast(func.jsonb_path_query_array(column, cast(TEXTS_IN_JSON, JSONPATH)), Text)
            for column in (event.changes, event.context, event.facts)
        ),
    ]
    found: list[ColumnElement[bool]] = [func.unaccent(text).ilike(pattern, escape="\\") for text in texts]

    # The reference of an entry, typed with or without its dash, or the whole number.
    digits = word.replace("-", "").lower()

    if len(digits) >= 8 and all(character in "0123456789abcdef" for character in digits):
        stored = func.replace(cast(event.correlation_id, Text), "-", "")
        found.append(stored.endswith(digits, autoescape=True))

    return or_(*found)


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
