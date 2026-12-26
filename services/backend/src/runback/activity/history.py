"""Reading history: the filtered, paginated list and what belongs to its lines.

Without `parent_id` the list holds tasks: events that are not part of another one. A task is listed when it,
or one of its parts, matches the filters.

A filter that fits few events first finds those by the indexes, and then their tasks. One that fits very many
goes through the tasks by time instead, and stops when the page is full. So no page reads the whole table.
"""

from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import (
    ARRAY,
    ColumnElement,
    Select,
    Uuid,
    and_,
    any_,
    false,
    func,
    literal,
    not_,
    or_,
    select,
    true,
    tuple_,
    union_all,
)
from sqlalchemy.orm import InstrumentedAttribute, Session, aliased

from runback.activity import about as about_thing
from runback.activity.models import ActivityEvent, Outcome
from runback.activity.search import has_word, search_words
from runback.activity.words import READS_PARTS, RETIRED_ACTIONS, RETIRED_PREFIXES, Kind, Parts, actions_of
from runback.core.enums import ActorType
from runback.core.errors import InvalidRequest
from runback.core.pagination import decode_cursor, encode_cursor

SortOrder = Literal["newest", "oldest"]
# The labels of rule 89. "undone" also holds lines that were corrected later.
Result = Literal["done", "partly", "failed", "cancelled", "refused", "waiting", "undone"]

# Parts shown with a task in the list; all of them are reached with `parent_id`.
MATCHING_PARTS_PER_TASK = 20
MARK_KINDS = ("new-files", "check-up")
# Work the owner asked for. What answers one of these is its result, and not a line of its own.
ASKED_ACTIONS = ("media.preview_requested", "media.full_check_requested")
# Up to here the lines that fit are looked up and counted. Above it the page says no number.
MAX_COUNTED = 10_000

type Event = type[ActivityEvent]
# One filter: the conditions of which one is enough. Each can use an index of its own, which PostgreSQL does
# not do for an OR that holds a subquery.
type Condition = Callable[[Event], list[ColumnElement[bool]]]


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
        return search_words(self.search or "")


@dataclass(frozen=True)
class ListPage:
    events: list[ActivityEvent]
    next_cursor: str | None
    # How many lines fit, for the first page with a filter, unless there are more than `MAX_COUNTED`.
    total: int | None = None


def list_events(
    db: Session,
    filters: Filters,
    *,
    timezone: ZoneInfo,
    parent_id: UUID | None = None,
    sort: SortOrder = "newest",
    cursor: str | None = None,
    limit: int,
    count: bool = False,
) -> ListPage:
    """One page, ordered by time and then id, so events of the same moment keep their place."""
    fitting = _find_tasks(db, filters, timezone) if parent_id is None and filters != Filters() else None
    shown = _listed(filters, timezone, parent_id, fitting)
    query = select(ActivityEvent).where(*shown)
    position = tuple_(ActivityEvent.occurred_at, ActivityEvent.id)
    total = None

    if cursor is not None:
        last = tuple_(*_read_cursor(cursor, sort))
        query = query.where(position < last if sort == "newest" else position > last)

    # Known already on the next pages.
    if fitting is not None and count:
        total = db.scalar(select(func.count()).select_from(ActivityEvent).where(*shown))

    if sort == "newest":
        query = query.order_by(ActivityEvent.occurred_at.desc(), ActivityEvent.id.desc())
    else:
        query = query.order_by(ActivityEvent.occurred_at, ActivityEvent.id)

    # One more than asked for tells whether there is a next page.
    events = list(db.scalars(query.limit(limit + 1)))

    if len(events) <= limit:
        return ListPage(events, None, total)

    events = events[:limit]
    next_cursor = encode_cursor([events[-1].occurred_at.isoformat(), str(events[-1].id), sort])

    return ListPage(events, next_cursor, total)


def count_newer(db: Session, filters: Filters, seen: ActivityEvent, *, timezone: ZoneInfo) -> int:
    """How many lines are newer than this one, up to `MAX_COUNTED`."""
    fitting = _find_tasks(db, filters, timezone) if filters != Filters() else None
    newer = (
        select(ActivityEvent.id)
        .where(
            *_listed(filters, timezone, None, fitting),
            tuple_(ActivityEvent.occurred_at, ActivityEvent.id) > tuple_(seen.occurred_at, seen.id),
        )
        .limit(MAX_COUNTED)
    )

    return db.scalar(select(func.count()).select_from(newer.subquery())) or 0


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
    conditions = _each_fits(ActivityEvent, _conditions(filters, timezone, words_of_one=False))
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


def parts_of(db: Session, events: Sequence[ActivityEvent]) -> dict[UUID, Parts]:
    """What the lines need of their parts, in a few queries for all of them. Events without parts stay out."""
    part = ActivityEvent
    ids = [event.id for event in events]
    counts = db.execute(
        select(part.parent_event_id, func.count(), func.bool_or(part.outcome == "failed"))
        .where(part.parent_event_id.in_(ids))
        .group_by(part.parent_event_id)
    ).all()
    with_parts = {task_id for task_id, _, _ in counts}
    read = _parts_to_read(db, [e.id for e in events if e.id in with_parts and e.action in READS_PARTS])
    games = _games_of_parts(db, [e.id for e in events if e.id in with_parts and e.action == "scan.finished"])

    return {
        task_id: Parts(number, has_failed, read.get(task_id, []), games.get(task_id, {}))
        for task_id, number, has_failed in counts
        if task_id is not None
    }


def _parts_to_read(db: Session, task_ids: Sequence[UUID]) -> dict[UUID, list[ActivityEvent]]:
    """Without the recordings that only left their playthrough because of the decision: a rule for a folder
    can have thousands of them. Those have nothing but names in their facts.
    """
    part = ActivityEvent
    only_followed = and_(
        part.action.in_(("game.corrected", "recordings.reviewed")),
        part.facts.op("-")("names") == {},
        not_(part.changes.has_key("reviewed_at")),
    )
    found: dict[UUID, list[ActivityEvent]] = defaultdict(list)

    if not task_ids:
        return found

    query = (
        select(part)
        .where(part.parent_event_id.in_(task_ids), func.coalesce(only_followed, false()).is_(False))
        .order_by(part.occurred_at, part.id)
    )

    for event in db.scalars(query):
        assert event.parent_event_id is not None
        found[event.parent_event_id].append(event)

    return found


def _games_of_parts(db: Session, task_ids: Sequence[UUID]) -> dict[UUID, dict[str | None, int]]:
    """Per check: its games with the number of files, the first name first."""
    found: dict[UUID, dict[str | None, int]] = defaultdict(dict)

    if not task_ids:
        return found

    game = ActivityEvent.context[("game", "name")].astext.label("game")
    parts = (
        select(ActivityEvent.parent_event_id, game)
        .where(ActivityEvent.parent_event_id.in_(task_ids))
        .subquery()
    )
    query = (
        select(parts.c.parent_event_id, parts.c.game, func.count())
        .group_by(parts.c.parent_event_id, parts.c.game)
        .order_by(func.count().desc(), parts.c.game)
    )

    for task_id, name, number in db.execute(query):
        found[task_id][name] = number

    return found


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


def _find_tasks(db: Session, filters: Filters, timezone: ZoneInfo) -> list[UUID] | None:
    """The tasks that match, or of which a part does. None when more than `MAX_COUNTED` events match."""
    query = (
        select(ActivityEvent.id, ActivityEvent.parent_event_id)
        .where(*_found_by_index(_conditions(filters, timezone)))
        .limit(MAX_COUNTED + 1)
    )
    # For a game with 1 in 20 events PostgreSQL would rather read the whole table than use the indexes, which
    # gets slower with every event that has nothing to do with the game. "Done" has no index, and needs none:
    # nearly everything is done, so the limit is reached soon.
    by_index_only = "done" not in filters.results

    if by_index_only:
        db.execute(select(func.set_config("enable_seqscan", "off", True)))

    found = db.execute(query).all()

    if by_index_only:
        db.execute(select(func.set_config("enable_seqscan", "on", True)))

    if len(found) > MAX_COUNTED:
        return None

    return list({parent_id or event_id for event_id, parent_id in found})


def _listed(
    filters: Filters, timezone: ZoneInfo, parent_id: UUID | None, fitting: Sequence[UUID] | None
) -> list[ColumnElement[bool]]:
    """Which events are lines of this list. `fitting`: the tasks that match, when they were looked up."""
    shown = [not_(_retired(ActivityEvent))]
    conditions = _conditions(filters, timezone)

    if parent_id is not None:
        return [ActivityEvent.parent_event_id == parent_id, *shown, *_each_fits(ActivityEvent, conditions)]

    asked = aliased(ActivityEvent)
    is_result = (
        select(asked.id)
        .where(asked.id == ActivityEvent.answers_event_id, asked.action.in_(ASKED_ACTIONS))
        .exists()
    )
    shown += [ActivityEvent.parent_event_id.is_(None), not_(is_result)]

    if fitting is not None:
        return [*shown, ActivityEvent.id == any_(literal(list(fitting), ARRAY(Uuid())))]

    if not conditions:
        return shown

    part = aliased(ActivityEvent)
    # Not an EXISTS: PostgreSQL may answer that by first reading all parts there are.
    part_matches = (
        select(true())
        .where(part.parent_event_id == ActivityEvent.id, *_each_fits(part, conditions))
        .limit(1)
        .scalar_subquery()
        .is_(True)
    )

    return [*shown, or_(and_(*_each_fits(ActivityEvent, conditions)), part_matches)]


def _retired(event: Event) -> ColumnElement[bool]:
    return or_(
        event.action.in_(RETIRED_ACTIONS),
        *(event.action.startswith(prefix, autoescape=True) for prefix in RETIRED_PREFIXES),
    )


# ---------------------------------------------------------------- filters


def _each_fits(event: Event, conditions: Sequence[Condition]) -> list[ColumnElement[bool]]:
    """To look at one event after the other."""
    return [or_(*condition(event)) for condition in conditions]


def _found_by_index(conditions: Sequence[Condition]) -> list[ColumnElement[bool]]:
    """The same, to find the events that fit without looking at the others."""
    found = []

    for condition in conditions:
        ways = condition(ActivityEvent)

        if len(ways) == 1:
            found.append(ways[0])
            continue

        other = aliased(ActivityEvent)
        found.append(
            ActivityEvent.id.in_(union_all(*(select(other.id).where(way) for way in condition(other))))
        )

    return found


def _conditions(filters: Filters, timezone: ZoneInfo, *, words_of_one: bool = True) -> list[Condition]:
    """Between filters all must fit; inside one filter one is enough.

    `words_of_one=False` picks the parts to show: one search word is enough for a part.
    """
    conditions: list[Condition] = []

    # Days are the owner's days; stored times are UTC.
    if filters.from_date is not None:
        first = _start_of_day(filters.from_date, timezone)
        conditions.append(lambda event: [event.occurred_at >= first])

    if filters.to_date is not None:
        end = _start_of_day(filters.to_date + timedelta(days=1), timezone)
        conditions.append(lambda event: [event.occurred_at < end])

    if filters.target_type is not None:
        target_type = _clean(filters.target_type)
        conditions.append(lambda event: [event.target_type == target_type])

    if filters.target_id is not None:
        target_id = _clean(filters.target_id)
        conditions.append(lambda event: [event.target_id == target_id])

    if filters.actions:
        conditions.append(lambda event: [_has_action(event, filters.actions)])

    if filters.actors:
        conditions.append(lambda event: [event.actor_type.in_(filters.actors)])

    if filters.outcomes:
        conditions.append(lambda event: [event.outcome.in_(filters.outcomes)])

    if filters.correlation_id is not None:
        conditions.append(lambda event: [event.correlation_id == filters.correlation_id])

    if filters.kinds:
        conditions.append(lambda event: [or_(*(_of_kind(event, kind) for kind in filters.kinds))])

    if filters.results:
        conditions.append(
            lambda event: [way for item in filters.results for way in _with_result(event, item)]
        )

    if filters.about is not None:
        thing = _clean(filters.about)
        conditions.append(lambda event: about_thing.conditions(event, thing))

    conditions += _word_conditions(filters, words_of_one=words_of_one)

    return conditions


def _word_conditions(filters: Filters, *, words_of_one: bool) -> list[Condition]:
    words = filters.words

    if not words:
        # Only punctuation was typed, which no line can have.
        return [lambda _event: [false()]] if (filters.search or "").strip() else []

    if words_of_one:
        return [_word_condition(word) for word in words]

    return [lambda event: [or_(*(has_word(event, word) for word in words))]]


def _word_condition(word: str) -> Condition:
    return lambda event: [has_word(event, word)]


def _has_action(event: Event, names: Sequence[str]) -> ColumnElement[bool]:
    """`game` also finds `game.renamed`, and `game.renamed` its undo."""
    clean = [_clean(name) for name in names]

    return or_(
        event.action.in_(clean), *(event.action.startswith(f"{name}.", autoescape=True) for name in clean)
    )


def _of_kind(event: Event, kind: Kind) -> ColumnElement[bool]:
    if kind in MARK_KINDS:
        return event.marks.contains([kind])

    # An undo has the kind of the change it belongs to.
    return _has_action(event, actions_of(kind))


def _with_result(event: Event, result: Result) -> list[ColumnElement[bool]]:
    """One of these is enough."""
    other = aliased(ActivityEvent)
    answered = event.id.in_(select(other.answers_event_id).where(other.answers_event_id.is_not(None)))
    corrected = event.id.in_(select(other.corrects_event_id).where(other.corrects_event_id.is_not(None)))
    part_failed = (
        select(other.id).where(other.parent_event_id == event.id, other.outcome == "failed").exists()
    )
    asked = event.action.in_(ASKED_ACTIONS)
    # Asked work ends as its latest result says, which stands in another event.
    has_result = and_(asked, answered)

    match result:
        case "done":
            # As one condition: nearly every event fits, so looking at them one by one is over soonest.
            return [
                or_(
                    and_(event.outcome == "succeeded", not_(part_failed), not_(has_result)),
                    event.id.in_(_asked_work_that_ended("succeeded")),
                    # A question or an absence that ended.
                    and_(event.outcome == "pending", not_(asked), answered),
                )
            ]
        case "partly":
            return [and_(event.outcome == "succeeded", event.id.in_(_tasks_with_failed_parts()))]
        case "failed" | "cancelled":
            return [
                and_(event.outcome == result, not_(has_result)),
                event.id.in_(_asked_work_that_ended(result)),
            ]
        case "refused":
            return [event.outcome == "rejected"]
        case "waiting":
            return [
                and_(event.outcome == "pending", not_(answered)),
                event.id.in_(_asked_work_that_ended("pending")),
            ]
        case "undone":
            return [corrected]


def _tasks_with_failed_parts() -> Select[UUID | None]:
    part = aliased(ActivityEvent)

    return select(part.parent_event_id).where(part.outcome == "failed", part.parent_event_id.is_not(None))


def _asked_work_that_ended(outcome: Outcome) -> Select[UUID | None]:
    """By its latest result: a try after a failure starts it again."""
    asked = aliased(ActivityEvent)
    result = aliased(ActivityEvent)
    number = func.row_number().over(
        partition_by=result.answers_event_id, order_by=(result.occurred_at.desc(), result.id.desc())
    )
    results = (
        select(result.answers_event_id, result.outcome, number.label("number"))
        .join(asked, asked.id == result.answers_event_id)
        .where(asked.action.in_(ASKED_ACTIONS))
        .subquery()
    )

    return select(results.c.answers_event_id).where(results.c.number == 1, results.c.outcome == outcome)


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
