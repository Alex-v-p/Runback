"""What the API shows of a job. The payload stays out: it is the handler's own business."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from runback.core.db import Json
from runback.jobs.models import AttemptOutcome, JobState

HIGHEST_PRIORITY_NUMBER = 1000
# A screen of a list, with both ids of each file.
MOST_VISIBLE_FILES = 400


class JobSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: str
    state: JobState
    stage: str | None
    progress_done: float | None
    progress_total: Annotated[float | None, Field(description="Null while the total is not known.")]
    progress_unit: str | None
    priority: Annotated[int, Field(description="Lower runs first.")]
    waiting_reason: Annotated[
        str | None,
        Field(description="Why a queued job does not start, such as source_offline. Null: its turn."),
    ]
    ahead: Annotated[
        int | None,
        Field(
            description="Jobs of the same resource that run or start first, 1000 at most. Null: not in line."
        ),
    ] = None
    attempts: int
    run_after: Annotated[
        datetime | None, Field(description="A queued job does not start before this, such as the next try.")
    ]
    error_code: Annotated[
        str | None, Field(description="Why the last attempt failed; also set while a next one waits.")
    ]
    error_detail: str | None
    pause_requested_at: Annotated[
        datetime | None, Field(description="Set until a running job reaches a point where it can pause.")
    ]
    cancel_requested_at: Annotated[
        datetime | None, Field(description="Set until a running job reaches a point where it can stop.")
    ]
    requested_by: str
    source_id: UUID | None
    target_type: str | None
    target_id: str | None
    parent_id: UUID | None
    correlation_id: UUID | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class JobAttemptView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    number: int
    started_at: datetime
    finished_at: datetime | None
    outcome: AttemptOutcome | None
    error_code: str | None
    error_detail: str | None


class JobDetail(BaseModel):
    job: JobSummary
    result: Json | None
    attempts: list[JobAttemptView]


class JobPriority(BaseModel):
    priority: Annotated[int, Field(ge=0, le=HIGHEST_PRIORITY_NUMBER, description="Lower runs first.")]


class FailedWork(BaseModel):
    source_id: UUID
    kind: Annotated[str | None, Field(description="Only this kind of work; all kinds when left out.")] = None


class RetriedJobs(BaseModel):
    jobs: int


class VisibleFiles(BaseModel):
    target_ids: Annotated[
        list[UUID],
        Field(
            min_length=1,
            max_length=MOST_VISIBLE_FILES,
            description="Ids of the files on screen without a picture: content ids, and entry ids.",
        ),
    ]


class MovedJobs(BaseModel):
    jobs: int
