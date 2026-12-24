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

from sqlalchemy import ColumnElement, and_, delete, exists, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from runback.core.browser import Browser
from runback.core.config import JobResource
from runback.core.db import Json
from runback.jobs import hanging
from runback.jobs.contracts import LeaseLost
from runback.jobs.hanging import MANY_STALLS, NOT_ANSWERING, RETRY_AFTER_STALL, STALLED
from runback.jobs.models import AttemptOutcome, Job, JobAttempt, JobState
from runback.jobs.registry import find_handler
from runback.jobs.results import record_end

FIRST_RETRY_DELAY = timedelta(seconds=10)
LONGEST_RETRY_DELAY = timedelta(hours=1)

WORKER_LOST = "worker_lost"
WORKER_LOST_DETAIL = "The worker stopped before the job was finished."
STALLED_DETAIL = "The work stopped answering. A folder may be hanging."

# On an attempt that was the last one, but may have saved its result just before it broke off. The next
# run sees that the result is there. Only once, so that work that kills its worker still ends.
ONE_MORE_LOOK_DETAIL = "This try broke off. One more looks whether the work was done already."
ONE_MORE_LOOK_DELAY = timedelta(minutes=1)

# Failures that mean the place of a file is away. Waiting for it uses up no try. By the code a handler
# raised, with the reason the job then shows while it waits. Not `source_unknown`: no source in use has
# the file, so there is nothing to wait for.
AWAY_REASONS = {reason: reason for reason in hanging.AWAY_REASONS}
AWAY_WAIT = timedelta(minutes=10)
LONGEST_AWAY_WAIT = timedelta(hours=1)

NO_SOURCE = "source_unknown"
NO_SOURCE_DETAIL = "No source that is in use has this version of the file any more."

# Shown on the attempts only: for the owner, work that the database broke off just waits its turn.
DATABASE_AWAY = "database_away"
DATABASE_BROKE_OFF = "database_broke_off"
FIRST_DATABASE_WAIT = timedelta(seconds=10)
LONGEST_DATABASE_WAIT = timedelta(minutes=5)
# A statement that makes the server crash looks the same as a server that goes away by itself.
BROKEN_OFF_FOR_FREE = 5


@dataclass(frozen=True)
class ClaimedJob:
    id: UUID
    kind: str
    payload: Json
    correlation_id: UUID | None
    lease_token: UUID
    # Where the owner asked for it.
    browser: Browser | None = None
    # The number of this attempt.
    attempt: int = 0
    # It looks whether a source that did not answer does so again.
    is_trying_source: bool = False


def claim_next(
    db: Session,
    *,
    worker: str,
    resources: Sequence[JobResource],
    lease: timedelta,
    take_lost: bool = True,
) -> ClaimedJob | None:
    """Takes the most urgent job that is due, or whose worker stopped renewing its lease.

    Without `take_lost` only a job that is due: just after an outage, the workers that still run have
    not renewed their leases yet.
    """
    while True:
        job = _lock_next_claimable(db, resources, take_lost=take_lost)

        if job is None:
            return None

        if job.state == "running" and not _take_from_lost_worker(db, job):
            continue

        lease_token = uuid4()
        is_trying_source = job.waiting_reason == NOT_ANSWERING

        try:
            with db.begin_nested():
                job.state = "running"
                job.attempts += 1
                job.waiting_reason = NOT_ANSWERING if is_trying_source else None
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
            attempt=job.attempts,
            is_trying_source=is_trying_source,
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
    may_have_saved: bool = False,
) -> None:
    """`may_have_saved`: it broke off at a moment when its result may be there already."""
    _fail(
        db,
        lock_owned(db, claimed),
        code=code,
        detail=NO_SOURCE_DETAIL if code == NO_SOURCE else detail,
        retryable=retryable,
        retry_after=retry_after,
        may_have_saved=may_have_saved,
    )


def _fail(
    db: Session,
    job: Job,
    *,
    code: str,
    detail: str,
    retryable: bool,
    retry_after: timedelta | None,
    may_have_saved: bool,
) -> None:
    next_state = _state_of_next_try(job)

    # A stop the owner asked for wins over another try.
    if retryable and job.cancel_requested_at is not None:
        _release(db, job, "cancelled", "cancelled", code, detail)
    elif retryable and _can_wait_for_source(job, code):
        _wait_without_a_try(
            db,
            job,
            "retrying",
            code,
            detail,
            first=retry_after or AWAY_WAIT,
            longest=LONGEST_AWAY_WAIT,
            waiting_reason=AWAY_REASONS[code],
        )
    elif retryable and job.attempts < job.max_attempts:
        job.run_after = func.clock_timestamp() + (retry_after or _backoff(_attempts_used(job)))
        _release(db, job, next_state, "retrying", code, detail)
    elif retryable and may_have_saved and _may_look_once_more(db, job):
        job.max_attempts += 1
        job.run_after = func.clock_timestamp() + ONE_MORE_LOOK_DELAY
        _release(db, job, next_state, "retrying", code, detail, attempt_detail=ONE_MORE_LOOK_DETAIL)
    else:
        _release(db, job, "failed", "failed", code, detail)


@dataclass(frozen=True)
class Stall:
    """What a handler that hung means for the rest."""

    # Its source, or the same work when it names none, waits from now on.
    is_held: bool
    # It is no accident any more.
    happens_often: bool


def finish_stalled(db: Session, claimed: ClaimedJob, *, source_answers: bool) -> Stall:
    """Takes the job from a handler that hangs. It uses up no try when its source does not answer."""
    job = lock_owned(db, claimed)
    happens_often = hanging.stalls_in_a_row(db, job) + 1 >= MANY_STALLS

    if not source_answers and job.cancel_requested_at is None and _has_more_tries(job):
        _wait_without_a_try(
            db,
            job,
            "retrying",
            STALLED,
            STALLED_DETAIL,
            first=RETRY_AFTER_STALL,
            longest=RETRY_AFTER_STALL,
            waiting_reason=NOT_ANSWERING,
        )
    else:
        _fail(
            db,
            job,
            code=STALLED,
            detail=STALLED_DETAIL,
            retryable=True,
            retry_after=RETRY_AFTER_STALL,
            may_have_saved=True,
        )

    return Stall(_hold_or_wake(db, job, source_answers, happens_often), happens_often)


def note_stall(db: Session, claimed: ClaimedJob, *, source_answers: bool) -> Stall:
    """Like `finish_stalled`, for a handler that hangs and whose job was taken back already."""
    job = db.scalars(
        select(Job)
        .where(Job.id == claimed.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    ).one()
    noted = db.scalar(
        update(JobAttempt)
        .where(
            JobAttempt.job_id == claimed.id,
            JobAttempt.number == claimed.attempt,
            JobAttempt.outcome == "lost",
        )
        .values(error_code=STALLED)
        .returning(JobAttempt.id)
    )

    if noted is not None and not source_answers and job.state == "queued" and _has_more_tries(job):
        # Losing the lease took a try, but the share is to blame.
        job.max_attempts += 1
        db.flush()

    happens_often = hanging.stalls_in_a_row(db, job) >= MANY_STALLS

    return Stall(_hold_or_wake(db, job, source_answers, happens_often), happens_often)


def _hold_or_wake(db: Session, job: Job, source_answers: bool, happens_often: bool) -> bool:
    """A source that answers is never held. The same work without a source is, when it keeps hanging:
    that keeps nobody else waiting, and each time costs a thread.
    """
    is_held = not source_answers or (job.source_id is None and happens_often)

    if is_held:
        hanging.hold(db, job, RETRY_AFTER_STALL)
    else:
        hanging.wake(db, job)

    return is_held


def source_answers(db: Session, claimed: ClaimedJob) -> None:
    """The job that tried the source gets on with its work, so the others need not wait for its end."""
    job = lock_owned(db, claimed)
    job.waiting_reason = None
    db.flush()
    hanging.wake(db, job)


def finish_database_away(db: Session, claimed: ClaimedJob, *, is_certain: bool) -> None:
    """Queues work again that the database broke off. That is not its fault, so it uses up no try.

    Unless it is not certain that the database went away by itself, and it happens every time.
    """
    job = lock_owned(db, claimed)

    if job.cancel_requested_at is not None:
        _release(db, job, "cancelled", "cancelled")
        return

    if is_certain:
        _wait_without_a_try(
            db,
            job,
            "interrupted",
            None,
            None,
            attempt_code=DATABASE_AWAY,
            first=FIRST_DATABASE_WAIT,
            longest=LONGEST_DATABASE_WAIT,
        )
        return

    broken_off = _times_broken_off(db, job)

    if broken_off >= BROKEN_OFF_FOR_FREE:
        _fail(
            db,
            job,
            code="database_error",
            detail="The database stopped each time this work ran. The log has the details.",
            retryable=True,
            retry_after=None,
            may_have_saved=True,
        )
        return

    job.max_attempts += 1
    job.run_after = func.clock_timestamp() + _backoff(broken_off + 1)
    _release(db, job, _state_of_next_try(job), "interrupted", attempt_code=DATABASE_BROKE_OFF)


def _times_broken_off(db: Session, job: Job) -> int:
    """In a row, right before this attempt."""
    codes = db.scalars(
        select(JobAttempt.error_code)
        .where(JobAttempt.job_id == job.id, JobAttempt.number < job.attempts)
        .order_by(JobAttempt.number.desc())
        .limit(BROKEN_OFF_FOR_FREE)
    ).all()

    return next((index for index, code in enumerate(codes) if code != DATABASE_BROKE_OFF), len(codes))


def _state_of_next_try(job: Job) -> JobState:
    return "paused" if job.pause_requested_at is not None else "queued"


def _wait_without_a_try(
    db: Session,
    job: Job,
    outcome: AttemptOutcome,
    code: str | None,
    detail: str | None,
    *,
    first: timedelta,
    longest: timedelta,
    waiting_reason: str | None = None,
    attempt_code: str | None = None,
) -> None:
    """Queues the job for a later look, that costs nothing.

    Looks that found the same share one attempt: something can be away for months. The pause grows
    with the time that this attempt has lasted by now.
    """
    earlier = db.scalars(
        select(JobAttempt).where(JobAttempt.job_id == job.id, JobAttempt.number == job.attempts - 1)
    ).one_or_none()
    pause = first

    if earlier is not None and (earlier.outcome, earlier.error_code) == (outcome, attempt_code or code):
        waited = db.scalars(select(func.clock_timestamp())).one() - earlier.started_at
        pause = max(first, min(waited, longest))
        db.execute(delete(JobAttempt).where(JobAttempt.job_id == job.id, JobAttempt.number == job.attempts))
        job.attempts -= 1
    else:
        job.max_attempts += 1

    job.run_after = func.clock_timestamp() + pause
    _release(db, job, _state_of_next_try(job), outcome, code, detail, attempt_code=attempt_code)
    job.waiting_reason = waiting_reason
    db.flush()


def _may_look_once_more(db: Session, job: Job) -> bool:
    """Not twice for one round of tries. A round ends when the job ends."""
    last_ending = (
        select(func.coalesce(func.max(JobAttempt.number), 0))
        .where(JobAttempt.job_id == job.id, JobAttempt.outcome.in_(("succeeded", "failed", "cancelled")))
        .scalar_subquery()
    )
    looked = select(JobAttempt.id).where(
        JobAttempt.job_id == job.id,
        JobAttempt.number > last_ending,
        JobAttempt.error_detail == ONE_MORE_LOOK_DETAIL,
    )

    return db.scalar(looked.limit(1)) is None


def _can_wait_for_source(job: Job, code: str) -> bool:
    """Not for work with a single try: its owner wants the answer now, and asks again."""
    return code in AWAY_REASONS and _has_more_tries(job)


def _has_more_tries(job: Job) -> bool:
    handler = find_handler(job.kind)

    return handler is not None and handler.max_attempts > 1


def _lock_next_claimable(db: Session, resources: Sequence[JobResource], *, take_lost: bool) -> Job | None:
    other = aliased(Job)
    must_wait_for_other = exists().where(other.exclusive_key == Job.exclusive_key, other.state == "running")
    is_due = and_(
        Job.state == "queued",
        or_(Job.run_after.is_(None), Job.run_after <= func.clock_timestamp()),
        ~must_wait_for_other,
        ~hanging.must_stay_back(),
    )
    is_claimable = or_(is_due, _lost_its_worker()) if take_lost else is_due

    return db.scalars(
        select(Job)
        .where(Job.resource.in_(resources), is_claimable)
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
    outcome: AttemptOutcome = "lost"
    attempt_detail: str | None = None

    if job.cancel_requested_at is not None:
        next_state = "cancelled"
    elif job.pause_requested_at is not None:
        job.max_attempts += 1
        next_state = "paused"
    elif job.attempts >= job.max_attempts and _may_look_once_more(db, job):
        job.max_attempts += 1
        attempt_detail = ONE_MORE_LOOK_DETAIL
    elif job.attempts >= job.max_attempts:
        next_state, outcome = "failed", "failed"

    _release(db, job, next_state, outcome, WORKER_LOST, WORKER_LOST_DETAIL, attempt_detail=attempt_detail)

    return next_state == "queued"


def _release(
    db: Session,
    job: Job,
    state: JobState,
    outcome: AttemptOutcome,
    error_code: str | None = None,
    error_detail: str | None = None,
    *,
    attempt_code: str | None = None,
    attempt_detail: str | None = None,
) -> None:
    """`attempt_code` and `attempt_detail` replace the reason on the attempt, not on the job."""
    was_trying_source = job.waiting_reason == NOT_ANSWERING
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

    _close_attempt(db, job, outcome, attempt_code or error_code, attempt_detail or error_detail)
    db.flush()

    if was_trying_source:
        _tell_whether_source_answered(db, job, outcome, error_code)

    if not is_finished:
        return

    if job.rerun_requested_at is None:
        record_end(db, job, after_attempt=True)
    else:
        # The same work runs once more, and that run tells how it ended.
        _queue_again(db, job)


def _tell_whether_source_answered(
    db: Session, job: Job, outcome: AttemptOutcome, error_code: str | None
) -> None:
    if outcome in ("interrupted", "lost", "paused"):
        # Nothing is known yet, so it stays the one to look.
        job.waiting_reason = NOT_ANSWERING if job.state in ("queued", "paused") else None
        db.flush()
    elif error_code != STALLED:
        hanging.wake(db, job)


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
