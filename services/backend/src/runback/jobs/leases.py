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

from sqlalchemy import ColumnElement, and_, exists, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from runback.core.browser import Browser
from runback.core.config import JobResource
from runback.core.db import Json
from runback.jobs.contracts import LeaseLost
from runback.jobs.models import AttemptOutcome, Job, JobAttempt, JobState
from runback.jobs.registry import find_handler
from runback.jobs.results import record_end

FIRST_RETRY_DELAY = timedelta(seconds=10)
LONGEST_RETRY_DELAY = timedelta(hours=1)

WORKER_LOST = "worker_lost"
WORKER_LOST_DETAIL = "The worker stopped before the job was finished."

# Failures that mean the place of a file is away, or that nothing is known about it. Waiting for it
# uses up no try. By the code a handler raised, with the reason the job then shows while it waits.
AWAY_REASONS = {
    "source_offline": "source_offline",
    "source_denied": "source_denied",
    "source_unknown": "source_unknown",
}
AWAY_WAIT = timedelta(minutes=10)


@dataclass(frozen=True)
class ClaimedJob:
    id: UUID
    kind: str
    payload: Json
    correlation_id: UUID | None
    lease_token: UUID
    # Where the owner asked for it.
    browser: Browser | None = None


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

        lease_token = uuid4()

        try:
            with db.begin_nested():
                job.state = "running"
                job.attempts += 1
                job.waiting_reason = None
                job.lease_owner = worker
                job.lease_token = lease_token
                job.lease_expires_at = func.clock_timestamp() + lease
                job.started_at = job.started_at or func.clock_timestamp()
                db.add(JobAttempt(job_id=job.id, number=job.attempts, worker=worker))
        except IntegrityError:
            # Another worker just started a job with the same exclusive key. The next look sees it.
            continue

        return ClaimedJob(
            id=job.id,
            kind=job.kind,
            payload=job.payload,
            correlation_id=job.correlation_id,
            lease_token=lease_token,
            browser=Browser(job.device_label, job.auth_session_id) if job.device_label else None,
        )


def recover_lost_jobs(db: Session) -> int:
    """Takes every job from a worker that stopped renewing, and returns how many there were.

    `claim_next` does this too, but only for the resources of its own worker. Without this, a job
    whose resource class was switched off after a crash would look as if it runs forever.
    """
    lost = db.scalars(
        select(Job)
        .where(_lost_its_worker())
        .order_by(Job.id)
        .with_for_update(skip_locked=True, key_share=True)
        .execution_options(populate_existing=True)
    ).all()

    for job in lost:
        _take_from_lost_worker(db, job)

    return len(lost)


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


def finish_stopped(
    db: Session,
    claimed: ClaimedJob,
    outcome: Literal["paused", "interrupted"],
    *,
    delay: timedelta | None = None,
) -> None:
    """Ends an attempt that `check_stop` broke off, by what the owner wants now.

    The owner may have cancelled or resumed the job since `check_stop` looked.
    """
    job = lock_owned(db, claimed)

    if job.cancel_requested_at is not None:
        _release(db, job, "cancelled", "cancelled")
        return

    # Stopping is not a failure, so it does not use up one of the attempts.
    job.max_attempts += 1

    if delay is not None:
        job.run_after = func.clock_timestamp() + delay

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
    elif retryable and _can_wait_for_source(job, code):
        job.max_attempts += 1
        job.run_after = func.clock_timestamp() + (retry_after or AWAY_WAIT)
        next_state: JobState = "paused" if job.pause_requested_at is not None else "queued"
        _release(db, job, next_state, "retrying", code, detail)
        job.waiting_reason = AWAY_REASONS[code]
        db.flush()
    elif retryable and job.attempts < job.max_attempts:
        job.run_after = func.clock_timestamp() + (retry_after or _backoff(_attempts_used(job)))
        next_state = "paused" if job.pause_requested_at is not None else "queued"
        _release(db, job, next_state, "retrying", code, detail)
    else:
        _release(db, job, "failed", "failed", code, detail)


def _can_wait_for_source(job: Job, code: str) -> bool:
    """Not for work with a single try: its owner wants the answer now, and asks again."""
    handler = find_handler(job.kind)

    return code in AWAY_REASONS and handler is not None and handler.max_attempts > 1


def _lock_next_claimable(db: Session, resources: Sequence[JobResource]) -> Job | None:
    other = aliased(Job)
    must_wait_for_other = exists().where(other.exclusive_key == Job.exclusive_key, other.state == "running")
    is_due = and_(
        Job.state == "queued",
        or_(Job.run_after.is_(None), Job.run_after <= func.clock_timestamp()),
        ~must_wait_for_other,
    )

    return db.scalars(
        select(Job)
        .where(Job.resource.in_(resources), or_(is_due, _lost_its_worker()))
        .order_by(Job.priority, Job.created_at, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True, key_share=True)
        .execution_options(populate_existing=True)
    ).one_or_none()


def _lost_its_worker() -> ColumnElement[bool]:
    return and_(Job.state == "running", Job.lease_expires_at < func.clock_timestamp())


def _take_from_lost_worker(db: Session, job: Job) -> bool:
    """Closes the attempt of a worker that disappeared. False when the job must not run again."""
    next_state: JobState = "queued"

    if job.cancel_requested_at is not None:
        next_state = "cancelled"
    elif job.pause_requested_at is not None:
        job.max_attempts += 1
        next_state = "paused"
    elif job.attempts >= job.max_attempts:
        next_state = "failed"

    _release(db, job, next_state, "lost", WORKER_LOST, WORKER_LOST_DETAIL)

    return next_state == "queued"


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
    job.waiting_reason = None

    is_finished = state in ("succeeded", "failed", "cancelled")

    if is_finished:
        job.finished_at = func.clock_timestamp()

    _close_attempt(db, job, outcome, error_code, error_detail)
    db.flush()

    if not is_finished:
        return

    if job.rerun_requested_at is None:
        record_end(db, job, after_attempt=True)
    else:
        # The same work runs once more, and that run tells how it ended.
        _queue_again(db, job)


def _queue_again(db: Session, job: Job) -> None:
    """A fresh job for the same work, because its input may have changed after `job` read it."""
    handler = find_handler(job.kind)
    request = job.rerun_request
    correlation_id = job.correlation_id

    if request is not None:
        correlation_id = UUID(request["correlation_id"]) if request["correlation_id"] else None

    job.rerun_requested_at = None
    job.rerun_request = None
    db.add(
        Job(
            kind=job.kind,
            payload=job.payload,
            dedupe_key=job.dedupe_key,
            exclusive_key=job.exclusive_key,
            resource=job.resource,
            priority=request["priority"] if request else job.priority,
            max_attempts=handler.max_attempts if handler else 1,
            correlation_id=correlation_id,
            requested_by=request["requested_by"] if request else job.requested_by,
            asked_event_id=job.asked_event_id,
            device_label=job.device_label,
            auth_session_id=job.auth_session_id,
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


def _attempts_used(job: Job) -> int:
    """How many tries failed since the job was queued or retried by hand, this one included.

    `attempts` itself also counts the times a pause or a restart broke the job off.
    """
    handler = find_handler(job.kind)
    allowed = handler.max_attempts if handler else job.max_attempts

    return max(1, allowed - (job.max_attempts - job.attempts))


def _backoff(attempts_used: int) -> timedelta:
    delay = FIRST_RETRY_DELAY

    for _ in range(attempts_used - 1):
        delay = min(delay * 2, LONGEST_RETRY_DELAY)

    return delay
