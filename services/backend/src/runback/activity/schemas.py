"""What the history API returns."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from runback.activity.models import Outcome
from runback.core.enums import ActorType


class ActivityEventOut(BaseModel):
    id: UUID
    occurred_at: datetime
    actor_type: ActorType
    actor_label: str | None
    action: str
    target_type: str
    target_id: str | None
    target_label: str | None
    outcome: Outcome
    summary: str
    changes: dict[str, Any] | None
    source: str
    correlation_id: UUID | None
    parent_event_id: UUID | None
    corrects_event_id: UUID | None
    ai: dict[str, Any] | None
    part_count: int
    # Later entries that correct or undo this one.
    corrected_by_ids: list[UUID]
    recordings_not_back: int | None = Field(
        description="Only for the undo of a game change: how many recordings are not back in the playthrough"
        " they were in before that change."
    )


class ActivityListItem(ActivityEventOut):
    # With filters: the first parts of this task that match them.
    matching_parts: list[ActivityEventOut]


class UndoStepOut(BaseModel):
    event_id: UUID
    target_type: str
    target_id: str | None
    target_label: str | None
    # Per field: `before` is the value now, `after` the value undo puts back.
    changes: dict[str, Any]


class UndoStateOut(BaseModel):
    available: bool
    # Why not: a stable code and a sentence for the owner.
    reason: str | None
    detail: str | None
    # The first steps, and how many there are in all.
    steps: list[UndoStepOut]
    step_count: int


class ActivityEventDetail(ActivityEventOut):
    # The first parts; the rest through the list with `parent_id`.
    parts: list[ActivityEventOut]
    # The entry this one corrects or undoes.
    original: ActivityEventOut | None
    corrections: list[ActivityEventOut]
    undo: UndoStateOut
