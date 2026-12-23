"""Handing work to the worker and steering it. The job table is the only channel between them."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import Select, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from runback.activity.service import Actor
from runback.core import clock
from runback.core.correlation import current_correlation_id
from runback.core.errors import Conflict, NotFound
from runback.jobs.models import ACTIVE_JOB_PREDICATE, ACTIVE_STATES, DEFAULT_PRIORITY, Job
from runback.jobs.registry import find_handler


def enqueue(
    db: Session,
    kind: str,
    payload: BaseModel,
    *,
    dedupe_key: str,
    priority: int = DEFAULT_PRIORITY,
    correlation_id: UUID | None = None,
    requested_by: Actor,
    run_after: datetime | None = None,
    parent_id: UUID | None = None,
    source_id: UUID | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
) -> Job:
    """Adds a job in the caller's transaction, or returns the active one with this dedupe key.

    An active job that has already started may have read its input before the caller changed it. The
    same work then runs once more, as a new job after this one ends. That job repeats the first
    payload, so the dedupe key must cover everything in the payload that matters.

    A job about a file names its source and its target.
    """
    handler = find_handler(kind)

    if handler is None:
        raise ValueError(f"No job handler is registered for {kind!r}")

    if not isinstance(payload, handler.payload):
        raise TypeError(f"{kind!r} takes a {handler.payload.__name__}")

    add_job = (
        insert(Job)
        .values(
            kind=kind,
            payload=payload.model_dump(mode="json"),
            dedupe_key=dedupe_key,
            resource=handler.resource,
            priority=priority,
            max_attempts=handler.max_attempts,
            run_after=run_after,
            correlation_id=correlation_id or current_correlation_id(),
            requested_by=_requester(requested_by),
            parent_id=parent_id,
            source_id=source_id,
            target_type=target_type,
            target_id=target_id,
        )
        .on_conflict_do_nothing(index_elements=[Job.kind, Job.dedupe_key], index_where=ACTIVE_JOB_PREDICATE)
        .returning(Job)
    )

    # The active job can finish between the insert and the select; then the insert works next time.
    while True:
        added = db.scalars(add_job).one_or_none()

        if added is not None:
            return added

        # The lock lasts until the caller commits: until then the job can neither start nor end.
        active = db.scalars(
            _active_jobs(kind, dedupe_key)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        ).one_or_none()

        if active is None:
            continue

        if active.attempts > 0:
            active.rerun_requested_at = clock.now()
            db.flush()

        return active


def request_cancel(db: Session, job_id: UUID) -> Job:
    """A running job stops at its next `check_stop`. A finished job stays as it is."""
    job = _lock_job(db, job_id)
    # Also takes back a rerun that was asked for before.
    job.rerun_requested_at = None

    if job.state in ("queued", "paused"):
        job.state = "cancelled"
        job.finished_at = clock.now()
    elif job.state == "running" and job.cancel_requested_at is None:
        job.cancel_requested_at = clock.now()

    db.flush()
    return job


def request_pause(db: Session, job_id: UUID) -> Job:
    """A running job pauses at its next `check_stop`."""
    job = _lock_job(db, job_id)

    if job.state == "queued":
        job.state = "paused"
    elif job.state == "running":
        job.pause_requested_at = job.pause_requested_at or clock.now()
    elif job.state != "paused":
        raise _wrong_state(job, "paused")

    db.flush()
    return job


def resume(db: Session, job_id: UUID) -> Job:
    job = _lock_job(db, job_id)

    if job.state == "paused":
        job.state = "queued"
    elif job.state not in ("queued", "running"):
        raise _wrong_state(job, "resumed")

    # Also takes back a pause that a running job has not acted on yet.
    job.pause_requested_at = None

    db.flush()
    return job


def retry(db: Session, job_id: UUID) -> Job:
    """Queues a failed or cancelled job again with fresh attempts. Its checkpoints are kept."""
    job = _lock_job(db, job_id)

    if job.state not in ("failed", "cancelled"):
        raise _wrong_state(job, "retried")

    if db.scalars(_active_jobs(job.kind, job.dedupe_key)).one_or_none() is not None:
        raise Conflict("The same work is already waiting or running.", code="job_already_active")

    handler = find_handler(job.kind)
    extra_attempts = handler.max_attempts if handler else 1

    job.state = "queued"
    job.max_attempts = job.attempts + extra_attempts
    job.run_after = None
    job.cancel_requested_at = None
    job.pause_requested_at = None
    job.error_code = None
    job.error_detail = None
    job.finished_at = None

    db.flush()
    return job


def set_priority(db: Session, job_id: UUID, priority: int) -> Job:
    """Lower runs first. Has no effect on a job that already runs."""
    job = _lock_job(db, job_id)
    job.priority = priority

    db.flush()
    return job


def _active_jobs(kind: str, dedupe_key: str) -> Select[Job]:
    """At most one, by the partial unique index."""
    return select(Job).where(Job.kind == kind, Job.dedupe_key == dedupe_key, Job.state.in_(ACTIVE_STATES))


def _lock_job(db: Session, job_id: UUID) -> Job:
    # The worker changes jobs too: lock the row and drop any older copy this session holds.
    statement = select(Job).where(Job.id == job_id).with_for_update(key_share=True)
    job = db.scalars(statement.execution_options(populate_existing=True)).one_or_none()

    if job is None:
        raise NotFound("This job does not exist.", code="job_not_found")

    return job


def _wrong_state(job: Job, action: str) -> Conflict:
    return Conflict(f"A job that is {job.state} cannot be {action}.", code="job_wrong_state")


def _requester(actor: Actor) -> str:
    return actor.type if actor.label is None else f"{actor.type}:{actor.label}"
