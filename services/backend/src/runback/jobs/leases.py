"""Claiming a job and finishing it, fenced by a lease token.

A worker owns a job only while the row still carries the token it was given at the claim. When a
lease expires, another worker may claim the job with a new token, and everything the first worker
still tries to save is refused. All times are the database's, so worker clocks do not matter.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, and_, func, or_, select, update
from sqlalchemy.orm import Session

from runback.core.config import JobResource
from runback.core.db import Json
from runback.jobs.contracts import LeaseLost
from runback.jobs.models import AttemptOutcome, Job, JobAttempt, JobState
from runback.jobs.registry import find_handler

FIRST_RETRY_DELAY = timedelta(seconds=10)
LONGEST_RETRY_DELAY = timedelta(hours=1)


@dataclass(frozen=True)
class ClaimedJob:
    id: UUID
    kind: str
    payload: Json
    correlation_id: UUID | None
    lease_token: UUID


def claim_next(
    db: Session, *, worker: str, resources: Sequence[JobResource], lease: timedelta
) -> ClaimedJob | None:
    """Takes the most urgent job that is due, or whose worker stopped renewing its lease."""
    while True:
        job = _lock_next_claimable(db, resources)

        if job is None:
            return None

        if job.state == "running" and not _take_from_lost_worker(db, job):
            continue

        job.state = "running"
        job.attempts += 1
        job.lease_owner = worker
        job.lease_token = uuid4()
        job.lease_expires_at = func.clock_timestamp() + lease
        job.started_at = job.started_at or func.clock_timestamp()
        db.add(JobAttempt(job_id=job.id, number=job.attempts, worker=worker))
        db.flush()

        return ClaimedJob(
            id=job.id,
            kind=job.kind,
            payload=job.payload,
            correlation_id=job.correlation_id,
            lease_token=job.lease_token,
        )


def renew(db: Session, claimed: ClaimedJob, lease: timedelta) -> None:
    renewed = db.scalar(
        update(Job)
        .where(*_owned_by(claimed))
        .values(lease_expires_at=func.clock_timestamp() + lease)
        .returning(Job.id)
    )

    if renewed is None:
        raise LeaseLost


def lock_owned(db: Session, claimed: ClaimedJob) -> Job:
    """The job, locked until the transaction ends, so nobody can take it over in between."""
    # key_share: child jobs that refer to this one can still be added meanwhile.
    statement = select(Job).where(*_owned_by(claimed)).with_for_update(key_share=True)
    job = db.scalars(statement.execution_options(populate_existing=True)).one_or_none()

    if job is None:
        raise LeaseLost

    return job


def finish_succeeded(db: Session, claimed: ClaimedJob, result: Json | None) -> None:
    job = lock_owned(db, claimed)
    job.result = result
    _release(db, job, "succeeded", "succeeded")


def finish_cancelled(db: Session, claimed: ClaimedJob) -> None:
    _release(db, lock_owned(db, claimed), "cancelled", "cancelled")


def finish_stopped(db: Session, claimed: ClaimedJob, outcome: Literal["paused", "interrupted"]) -> None:
    """Ends an attempt that `check_stop` broke off, by what the owner wants now.

    The owner may have cancelled or resumed the job since `check_stop` looked.
    """
    job = lock_owned(db, claimed)

    if job.cancel_requested_at is not None:
        _release(db, job, "cancelled", "cancelled")
        return

    # Stopping is not a failure, so it does not use up one of the attempts.
    job.max_attempts += 1
    _release(db, job, "paused" if job.pause_requested_at is not None else "queued", outcome)


def finish_failed(
    db: Session,
    claimed: ClaimedJob,
    *,
    code: str,
    detail: str,
    retryable: bool,
    retry_after: timedelta | None = None,
) -> None:
    job = lock_owned(db, claimed)

    # A stop the owner asked for wins over another try.
    if retryable and job.cancel_requested_at is not None:
        _release(db, job, "cancelled", "cancelled", code, detail)
    elif retryable and job.attempts < job.max_attempts:
        job.run_after = func.clock_timestamp() + (retry_after or _backoff(job.attempts))
        next_state: JobState = "paused" if job.pause_requested_at is not None else "queued"
        _release(db, job, next_state, "retrying", code, detail)
    else:
        _release(db, job, "failed", "failed", code, detail)


def _lock_next_claimable(db: Session, resources: Sequence[JobResource]) -> Job | None:
    now = func.clock_timestamp()
    is_due = and_(Job.state == "queued", or_(Job.run_after.is_(None), Job.run_after <= now))
    lost_its_worker = and_(Job.state == "running", Job.lease_expires_at < now)

    return db.scalars(
        select(Job)
        .where(Job.resource.in_(resources), or_(is_due, lost_its_worker))
        .order_by(Job.priority, Job.created_at, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True, key_share=True)
        .execution_options(populate_existing=True)
    ).one_or_none()


def _take_from_lost_worker(db: Session, job: Job) -> bool:
    """Closes the attempt of a worker that disappeared. False when the job must not run again."""
    detail = "The worker stopped before the job was finished."

    if job.cancel_requested_at is not None:
        _release(db, job, "cancelled", "lost", "worker_lost", detail)
        return False

    if job.pause_requested_at is not None:
        job.max_attempts += 1
        _release(db, job, "paused", "lost", "worker_lost", detail)
        return False

    if job.attempts >= job.max_attempts:
        _release(db, job, "failed", "lost", "worker_lost", detail)
        return False

    _close_attempt(db, job, "lost", "worker_lost", detail)
    return True


def _release(
    db: Session,
    job: Job,
    state: JobState,
    outcome: AttemptOutcome,
    error_code: str | None = None,
    error_detail: str | None = None,
) -> None:
    job.state = state
    job.lease_owner = None
    job.lease_token = None
    job.lease_expires_at = None
    job.cancel_requested_at = None
    job.pause_requested_at = None
    job.error_code = error_code
    job.error_detail = error_detail

    is_finished = state in ("succeeded", "failed", "cancelled")

    if is_finished:
        job.finished_at = func.clock_timestamp()

    _close_attempt(db, job, outcome, error_code, error_detail)
    db.flush()

    if is_finished and job.rerun_requested_at is not None:
        _queue_again(db, job)


def _queue_again(db: Session, job: Job) -> None:
    """A fresh job for the same work, because its input may have changed after `job` read it."""
    handler = find_handler(job.kind)

    job.rerun_requested_at = None
    db.add(
        Job(
            kind=job.kind,
            payload=job.payload,
            dedupe_key=job.dedupe_key,
            resource=job.resource,
            priority=job.priority,
            max_attempts=handler.max_attempts if handler else 1,
            correlation_id=job.correlation_id,
            requested_by=job.requested_by,
            parent_id=job.parent_id,
            source_id=job.source_id,
            target_type=job.target_type,
            target_id=job.target_id,
        )
    )
    db.flush()


def _close_attempt(
    db: Session, job: Job, outcome: AttemptOutcome, error_code: str | None, error_detail: str | None
) -> None:
    db.execute(
        update(JobAttempt)
        .where(JobAttempt.job_id == job.id, JobAttempt.number == job.attempts)
        .values(
            finished_at=func.clock_timestamp(),
            outcome=outcome,
            error_code=error_code,
            error_detail=error_detail,
        )
    )


def _owned_by(claimed: ClaimedJob) -> tuple[ColumnElement[bool], ...]:
    return (Job.id == claimed.id, Job.lease_token == claimed.lease_token, Job.state == "running")


def _backoff(attempts: int) -> timedelta:
    return min(FIRST_RETRY_DELAY * 2 ** (attempts - 1), LONGEST_RETRY_DELAY)
