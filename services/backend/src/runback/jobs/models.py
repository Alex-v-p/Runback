from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import ForeignKey, Index, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from runback.core import clock
from runback.core.config import JobResource
from runback.core.db import Base, Json
from runback.core.enums import one_of
from runback.core.ids import new_id

JobState = Literal["queued", "running", "paused", "succeeded", "failed", "cancelled"]
AttemptOutcome = Literal["succeeded", "failed", "retrying", "cancelled", "paused", "interrupted", "lost"]

# While a job is in one of these states, no second job with the same kind and dedupe key exists.
ACTIVE_STATES: tuple[JobState, ...] = ("queued", "running", "paused")
ACTIVE_JOB_PREDICATE = text("state IN ('queued', 'running', 'paused')")
RUNNING_JOB_PREDICATE = text("state = 'running'")

DEFAULT_PRIORITY = 100


class Job(Base):
    __tablename__ = "job"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(Text)
    payload: Mapped[Json]
    dedupe_key: Mapped[str] = mapped_column(Text)
    # Of the jobs that share this key, only one runs at a time.
    exclusive_key: Mapped[str | None] = mapped_column(Text, index=True)
    state: Mapped[JobState] = mapped_column(Text, default="queued")
    resource: Mapped[JobResource] = mapped_column(Text)
    # Lower runs first.
    priority: Mapped[int] = mapped_column(default=DEFAULT_PRIORITY)
    attempts: Mapped[int] = mapped_column(default=0)
    max_attempts: Mapped[int]
    run_after: Mapped[datetime | None]

    lease_owner: Mapped[str | None] = mapped_column(Text)
    lease_token: Mapped[UUID | None]
    lease_expires_at: Mapped[datetime | None]
    cancel_requested_at: Mapped[datetime | None]
    pause_requested_at: Mapped[datetime | None]
    # The same work was asked for after this job had started: it is queued again when this job ends.
    rerun_requested_at: Mapped[datetime | None]
    # Who asked for that: the `requested_by`, `correlation_id` and `priority` of the next job.
    rerun_request: Mapped[Json | None]

    progress_done: Mapped[float | None]
    progress_total: Mapped[float | None]
    progress_unit: Mapped[str | None] = mapped_column(Text)
    stage: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)
    result: Mapped[Json | None]

    correlation_id: Mapped[UUID | None] = mapped_column(index=True)
    requested_by: Mapped[str] = mapped_column(Text)
    # The history entry of the owner who asked for it. Its result names that entry.
    asked_event_id: Mapped[UUID | None] = mapped_column(ForeignKey("activity_event.id"), index=True)
    # The browser it was asked in, for the history entries of the owner that the work itself writes.
    device_label: Mapped[str | None] = mapped_column(Text)
    auth_session_id: Mapped[UUID | None]
    # A code for why a queued job does not start, such as an absent source. NULL: it waits for its turn.
    waiting_reason: Mapped[str | None] = mapped_column(Text)
    parent_id: Mapped[UUID | None] = mapped_column(ForeignKey("job.id"), index=True)
    # What the job is about, so that work can be counted and retried per source and per file.
    source_id: Mapped[UUID | None] = mapped_column(ForeignKey("source.id"))
    # The year of that file, which can be a share of its own: when it hangs, only its work waits. NULL: not
    # known, or work on a whole source.
    dataset_id: Mapped[UUID | None] = mapped_column(ForeignKey("dataset.id"))
    target_type: Mapped[str | None] = mapped_column(Text)
    target_id: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]

    __table_args__ = (
        one_of("state", JobState),
        one_of("resource", JobResource),
        Index(
            "uq_job_active_dedupe_key",
            "kind",
            "dedupe_key",
            unique=True,
            postgresql_where=ACTIVE_JOB_PREDICATE,
        ),
        Index(
            "uq_job_running_exclusive_key",
            "exclusive_key",
            unique=True,
            postgresql_where=RUNNING_JOB_PREDICATE,
        ),
        Index(None, "kind", "dedupe_key"),
        Index(None, "state", "resource", "priority", "created_at"),
        Index(None, "source_id", "state"),
        Index(None, "dataset_id", "state"),
        Index(None, "target_type", "target_id"),
        # Open pages ask often what work of the owner ended.
        Index(None, "requested_by", "finished_at"),
    )


class JobAttempt(Base):
    __tablename__ = "job_attempt"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    job_id: Mapped[UUID] = mapped_column(ForeignKey("job.id"))
    number: Mapped[int]
    worker: Mapped[str] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(default=clock.now)
    finished_at: Mapped[datetime | None]
    outcome: Mapped[AttemptOutcome | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (one_of("outcome", AttemptOutcome), UniqueConstraint("job_id", "number"))


class JobCheckpoint(Base):
    __tablename__ = "job_checkpoint"

    job_id: Mapped[UUID] = mapped_column(ForeignKey("job.id"), primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    data: Mapped[Json]
    created_at: Mapped[datetime] = mapped_column(default=clock.now)


class PeriodicSlot(Base):
    """The last time slot in which a periodic job was started for a target.

    Kept apart from the jobs: a slot stays used after its job has finished, failed or been paused.
    """

    __tablename__ = "periodic_slot"

    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    target_key: Mapped[str] = mapped_column(Text, primary_key=True)
    slot_start: Mapped[datetime]
    # When it really started. NULL for a slot from before this was kept.
    started_at: Mapped[datetime | None]
