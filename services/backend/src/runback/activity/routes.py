"""History: list, filter, search, one entry, and undo. Entries have no other way to change."""

from collections.abc import Sequence
from datetime import date
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from runback.activity import history, undo
from runback.activity.lines import present
from runback.activity.models import ActivityEvent, Outcome
from runback.activity.schemas import (
    ActivityEventDetail,
    ActivityEventOut,
    ActivityListItem,
    ActivityPage,
    FoundFile,
    NewLines,
    UndoStateOut,
    UndoStepOut,
)
from runback.activity.service import OWNER
from runback.activity.words import Kind
from runback.core.config import get_settings
from runback.core.db import DbSession
from runback.core.enums import ActorType
from runback.core.errors import InvalidRequest, NotFound
from runback.core.pagination import Page, PageCursor, PageLimit, decode_cursor, encode_cursor
from runback.sources.models import Entry

router = APIRouter(tags=["activity"])

PARTS_IN_DETAIL = 50
UNDO_STEPS_IN_DETAIL = 50
NEW_FILES_IN_DETAIL = 3
# One page of the list, which the page keeps fresh.
MAX_LINES_BY_ID = 60

# The bounds keep the conversion to UTC inside the years that Python can hold.
Day = Annotated[
    date | None,
    Query(ge=date(1900, 1, 1), le=date(9000, 1, 1), description="A day in the owner's time zone."),
]


def activity_filters(
    from_date: Day = None,
    to_date: Day = None,
    target_type: Annotated[str | None, Query(max_length=100)] = None,
    target_id: Annotated[str | None, Query(max_length=200)] = None,
    action: Annotated[
        list[str] | None,
        Query(max_length=20, description="An action, or its start: `game` finds `game.renamed`."),
    ] = None,
    actor: Annotated[list[ActorType] | None, Query()] = None,
    outcome: Annotated[list[Outcome] | None, Query()] = None,
    correlation_id: UUID | None = None,
    q: Annotated[str | None, Query(max_length=200, description="Every word must fit.")] = None,
    kind: Annotated[list[Kind] | None, Query()] = None,
    result: Annotated[list[history.Result] | None, Query()] = None,
    about: Annotated[str | None, Query(max_length=1100, description="One thing, as `game:<id>`.")] = None,
) -> history.Filters:
    return history.Filters(
        from_date=from_date,
        to_date=to_date,
        target_type=target_type,
        target_id=target_id,
        actions=action or (),
        actors=actor or (),
        outcomes=outcome or (),
        correlation_id=correlation_id,
        search=q,
        kinds=kind or (),
        results=result or (),
        about=about,
    )


ActivityFilters = Annotated[history.Filters, Depends(activity_filters)]


@router.get("/activity")
def list_activity(
    db: DbSession,
    filters: ActivityFilters,
    parent_id: Annotated[UUID | None, Query(description="List the parts of this task.")] = None,
    around: Annotated[UUID | None, Query(description="Start at the day of this entry.")] = None,
    sort: history.SortOrder = "newest",
    cursor: PageCursor = None,
    limit: PageLimit = 50,
) -> ActivityPage:
    timezone = ZoneInfo(get_settings().timezone)
    newer_cursor = None
    is_first_page = cursor is None

    if around is not None and cursor is None:
        cursor, newer_cursor = history.cursors_around(_event(db, around), timezone)
        sort = "newest"

    page = history.list_events(
        db,
        filters,
        timezone=timezone,
        parent_id=parent_id,
        sort=sort,
        cursor=cursor,
        limit=limit,
        count=is_first_page,
    )

    return ActivityPage(
        items=_items(db, page.events, filters, timezone, is_task_list=parent_id is None),
        next_cursor=page.next_cursor,
        total=page.total,
        newer_cursor=newer_cursor,
    )


@router.get("/activity/new")
def count_new_activity(db: DbSession, filters: ActivityFilters, since: UUID) -> NewLines:
    """How many lines are newer than the newest one on screen, up to 10,000."""
    timezone = ZoneInfo(get_settings().timezone)
    seen = _event(db, since)

    return NewLines(count=history.count_newer(db, filters, seen, timezone=timezone))


@router.get("/activity/lines")
def refresh_activity_lines(
    db: DbSession,
    id: Annotated[list[UUID], Query(max_length=MAX_LINES_BY_ID)],
) -> list[ActivityEventOut]:
    """Loaded lines again, because a label or second line can change later."""
    events = db.scalars(select(ActivityEvent).where(ActivityEvent.id.in_(id)))

    return present(db, list(events))


@router.get("/activity/{event_id}")
def get_activity_event(db: DbSession, event_id: UUID) -> ActivityEventDetail:
    event = _event(db, event_id)
    timezone = ZoneInfo(get_settings().timezone)
    parts = history.list_events(
        db, history.Filters(), timezone=timezone, parent_id=event.id, sort="oldest", limit=PARTS_IN_DETAIL
    ).events
    original = None if event.corrects_event_id is None else db.get(ActivityEvent, event.corrects_event_id)
    corrections = history.corrections_of(db, [event.id]).get(event.id, [])
    related = [event, *parts, *corrections, *([original] if original else [])]
    presented = {item.id: item for item in present(db, related)}
    new_files, new_file_count = _new_files(db, event.id)

    return ActivityEventDetail(
        **presented[event.id].model_dump(),
        parts=[presented[part.id] for part in parts],
        original=None if original is None else presented[original.id],
        corrections=[presented[correction.id] for correction in corrections],
        undo=_undo_state(undo.plan(db, event, OWNER)),
        new_files=new_files,
        new_file_count=new_file_count,
    )


@router.get("/activity/{event_id}/new-files")
def list_new_files(
    db: DbSession, event_id: UUID, cursor: PageCursor = None, limit: PageLimit = 50
) -> Page[FoundFile]:
    """The files that a check found for the first time. There is no event for each of them."""
    query = select(Entry).where(Entry.first_seen_event_id == event_id, Entry.kind == "file")

    if cursor is not None:
        query = query.where(Entry.id > _file_cursor(cursor))

    found = list(db.scalars(query.order_by(Entry.id).limit(limit + 1)))
    next_cursor = encode_cursor([str(found[limit - 1].id)]) if len(found) > limit else None

    return Page(items=_found_files(db, found[:limit]), next_cursor=next_cursor)


@router.post("/activity/{event_id}/undo")
def undo_activity_event(db: DbSession, event_id: UUID) -> ActivityEventOut:
    """Returns the new entry that records the undo; asking twice returns the same one."""
    compensation = undo.undo(db, event_id, actor=OWNER, source="web")

    return present(db, [compensation])[0]


def _event(db: Session, event_id: UUID) -> ActivityEvent:
    event = db.get(ActivityEvent, event_id)

    if event is None:
        raise NotFound("This history entry does not exist.")

    return event


def _items(
    db: Session,
    events: Sequence[ActivityEvent],
    filters: history.Filters,
    timezone: ZoneInfo,
    *,
    is_task_list: bool,
) -> list[ActivityListItem]:
    task_ids = [event.id for event in events] if is_task_list else []
    parts = history.matching_parts(db, task_ids, filters, timezone=timezone)
    all_events = [*events, *(part for found in parts.values() for part in found)]
    presented = {item.id: item for item in present(db, all_events, words=filters.words)}

    return [
        ActivityListItem(
            **presented[event.id].model_dump(),
            matching_parts=[presented[part.id] for part in parts.get(event.id, [])],
        )
        for event in events
    ]


def _new_files(db: Session, event_id: UUID) -> tuple[list[FoundFile], int]:
    query = select(Entry).where(Entry.first_seen_event_id == event_id, Entry.kind == "file")
    number = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    first = db.scalars(query.order_by(Entry.name, Entry.id).limit(NEW_FILES_IN_DETAIL)).all()

    return _found_files(db, first), number


def _found_files(db: Session, entries: Sequence[Entry]) -> list[FoundFile]:
    """Under the name it was found with, and with the id that leads to it now: a file that turned out to be a
    known one was joined into the entry of that one.
    """
    now = {entry.id: entry for entry in entries}
    left = {entry.id: entry.joined_into_id for entry in entries if entry.joined_into_id is not None}

    # Mostly one step. An entry that others were joined into can be joined itself.
    while left:
        targets = {row.id: row for row in db.scalars(select(Entry).where(Entry.id.in_(left.values())))}
        now |= {entry_id: targets[target_id] for entry_id, target_id in left.items()}
        left = {entry_id: joined for entry_id in left if (joined := now[entry_id].joined_into_id) is not None}

    return [
        FoundFile(id=now[entry.id].id, name=entry.name, is_there=now[entry.id].presence == "present")
        for entry in entries
    ]


def _file_cursor(cursor: str) -> UUID:
    value = decode_cursor(cursor, length=1)[0]

    try:
        return UUID(str(value))
    except ValueError as error:
        raise InvalidRequest("This page link is no longer valid.", code="invalid_cursor") from error


def _undo_state(outline: undo.UndoPlan) -> UndoStateOut:
    steps = [
        UndoStepOut(
            event_id=step.event.id,
            target_type=step.event.target_type,
            target_id=step.event.target_id,
            target_label=step.event.target_label,
            changes=step.changes,
        )
        for step in outline.steps[:UNDO_STEPS_IN_DETAIL]
    ]

    return UndoStateOut(
        available=outline.available,
        reason=outline.reason,
        detail=outline.detail,
        steps=steps,
        step_count=len(outline.steps),
    )
