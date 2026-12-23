"""History: list, filter, search, one entry, and undo. Entries have no other way to change."""

from collections.abc import Sequence
from datetime import date
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query
from sqlalchemy.orm import Session

from runback.activity import history, undo
from runback.activity.models import ActivityEvent, Outcome
from runback.activity.schemas import (
    ActivityEventDetail,
    ActivityEventOut,
    ActivityListItem,
    UndoStateOut,
    UndoStepOut,
)
from runback.activity.service import OWNER
from runback.core.config import get_settings
from runback.core.db import DbSession
from runback.core.enums import ActorType
from runback.core.errors import NotFound
from runback.core.pagination import Page, PageCursor, PageLimit

router = APIRouter(tags=["activity"])

PARTS_IN_DETAIL = 50
UNDO_STEPS_IN_DETAIL = 50

# The bounds keep the conversion to UTC inside the years that Python can hold.
Day = Annotated[
    date | None,
    Query(ge=date(1900, 1, 1), le=date(9000, 1, 1), description="A day in the owner's time zone."),
]


@router.get("/activity")
def list_activity(
    db: DbSession,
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
    q: Annotated[str | None, Query(max_length=200, description="Text in the entry.")] = None,
    parent_id: Annotated[UUID | None, Query(description="List the parts of this task.")] = None,
    sort: history.SortOrder = "newest",
    cursor: PageCursor = None,
    limit: PageLimit = 50,
) -> Page[ActivityListItem]:
    filters = history.Filters(
        from_date=from_date,
        to_date=to_date,
        target_type=target_type,
        target_id=target_id,
        actions=action or (),
        actors=actor or (),
        outcomes=outcome or (),
        correlation_id=correlation_id,
        search=q,
    )
    timezone = ZoneInfo(get_settings().timezone)
    events, next_cursor = history.list_events(
        db, filters, timezone=timezone, parent_id=parent_id, sort=sort, cursor=cursor, limit=limit
    )

    task_ids = [] if parent_id is not None else [event.id for event in events]
    parts = history.matching_parts(db, task_ids, filters, timezone=timezone)
    all_events = [*events, *(part for found in parts.values() for part in found)]
    presented = {item.id: item for item in _present(db, all_events)}

    items = [
        ActivityListItem(
            **presented[event.id].model_dump(),
            matching_parts=[presented[part.id] for part in parts.get(event.id, [])],
        )
        for event in events
    ]

    return Page(items=items, next_cursor=next_cursor)


@router.get("/activity/{event_id}")
def get_activity_event(db: DbSession, event_id: UUID) -> ActivityEventDetail:
    event = db.get(ActivityEvent, event_id)

    if event is None:
        raise NotFound("This history entry does not exist.")

    timezone = ZoneInfo(get_settings().timezone)
    parts, _ = history.list_events(
        db, history.Filters(), timezone=timezone, parent_id=event.id, sort="oldest", limit=PARTS_IN_DETAIL
    )
    original = None if event.corrects_event_id is None else db.get(ActivityEvent, event.corrects_event_id)
    corrections = history.corrections_of(db, [event.id]).get(event.id, [])
    related = [event, *parts, *corrections, *([original] if original else [])]
    presented = {item.id: item for item in _present(db, related)}

    return ActivityEventDetail(
        **presented[event.id].model_dump(),
        parts=[presented[part.id] for part in parts],
        original=None if original is None else presented[original.id],
        corrections=[presented[correction.id] for correction in corrections],
        undo=_undo_state(undo.plan(db, event, OWNER)),
    )


@router.post("/activity/{event_id}/undo")
def undo_activity_event(db: DbSession, event_id: UUID) -> ActivityEventOut:
    """Returns the new entry that records the undo; asking twice returns the same one."""
    compensation = undo.undo(db, event_id, actor=OWNER, source="web")

    return _present(db, [compensation])[0]


def _present(db: Session, events: Sequence[ActivityEvent]) -> list[ActivityEventOut]:
    ids = [event.id for event in events]
    counts = history.part_counts(db, ids)
    corrections = history.corrections_of(db, ids)

    return [
        ActivityEventOut.model_validate(
            {
                **{
                    name: getattr(event, name)
                    for name in ActivityEventOut.model_fields
                    if name not in ("part_count", "corrected_by_ids", "recordings_not_back")
                },
                "part_count": counts.get(event.id, 0),
                "corrected_by_ids": [correction.id for correction in corrections.get(event.id, [])],
                "recordings_not_back": undo.recordings_not_back(event),
            }
        )
        for event in events
    ]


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
