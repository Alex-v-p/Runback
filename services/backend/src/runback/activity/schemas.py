"""What the history API returns."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from runback.activity.models import Mark, Outcome
from runback.activity.words import Kind
from runback.core.enums import ActorType
from runback.core.pagination import Page


class ActivityLink(BaseModel):
    id: UUID
    occurred_at: datetime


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
    title: str = Field(description="The sentence of Activity.")
    detail: str | None = Field(description="The second line.")
    history_title: str = Field(description="The sentence in the history of the thing itself.")
    kind: Kind | None
    marks: list[Mark]
    context: dict[str, Any] | None = Field(description="What it was about, with the names of then.")
    device_label: str | None
    reference: str | None
    answers_event_id: UUID | None = Field(description="The question, absence or work that this one ends.")
    answered_by: ActivityLink | None
    undone_by: ActivityLink | None
    can_undo: bool = Field(description="Whether `POST /activity/{id}/undo` would be carried out now.")
    found: str | None = Field(description="With search words that the two lines don't show: where they are.")
    part_count: int
    has_failed_parts: bool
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


class ActivityPage(Page[ActivityListItem]):
    total: int | None = Field(
        None,
        description="How many lines fit. Only on the first page, with a search or a filter, and empty when "
        "more than 10,000 entries fit.",
    )
    newer_cursor: str | None = Field(None, description="With `around`: the lines above, with `sort=oldest`.")


class NewLines(BaseModel):
    count: int


class FoundFile(BaseModel):
    id: UUID = Field(description="Of the file now: of the known file, when it turned out to be that one.")
    name: str = Field(description="The name it was found with.")
    is_there: bool = Field(description="False when it is no longer in its folder.")


class ActivityEventDetail(ActivityEventOut):
    # The first parts; the rest through the list with `parent_id`.
    parts: list[ActivityEventOut]
    # The entry this one corrects or undoes.
    original: ActivityEventOut | None
    corrections: list[ActivityEventOut]
    undo: UndoStateOut
    new_files: list[FoundFile] = Field(description="For a check: the first files it found.")
    new_file_count: int
