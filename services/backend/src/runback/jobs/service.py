"""Handing work to the worker and steering it. The job table is the only channel between them."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import ColumnElement, Select, and_, exists, func, or_, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from runback.activity.service import OWNER, Actor
from runback.core import clock
from runback.core.browser import current_browser
from runback.core.correlation import current_correlation_id
from runback.core.errors import Conflict, NotFound
from runback.jobs.contracts import JobHandler
from runback.jobs.hanging import NOT_ANSWERING
from runback.jobs.models import (
    ACTIVE_JOB_PREDICATE,
    ACTIVE_STATES,
    DEFAULT_PRIORITY,
    Job,
    JobAttempt,
    JobCheckpoint,
    JobState,
)
from runback.jobs.registry import find_handler, is_periodic
from runback.jobs.results import record_end, record_retry

# Open pages ask often, and "more than a thousand" says enough.
MOST_AHEAD = 1000
# Just behind what the owner asked for.
VISIBLE_PRIORITY = 15
# The work that gives a file in a list its picture.
PICTURE_KINDS = ("media.check", "media.pictures", "documents.read")

# ---------------------------------------------------------------- handing over work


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
    exclusive_key: str | None = None,
    exclusive_target: str | None = None,
) -> Job:
    """Adds a job in the caller's transaction, or returns the active one with this dedupe key.

    A job that waits moves up: it takes the more urgent priority and the earlier start. When the owner
    asks, the wait before an automatic retry ends too.

    An active job that has already started may have read its input before the caller changed it. The
    same work then runs once more, as a new job after this one ends. That job repeats the first
    payload, so the dedupe key must cover everything in the payload that matters. It carries the
    requester and correlation id of the latest request, and the most urgent priority asked for.

    Call it last in the transaction: it locks an existing job until the transaction ends. A handler
    must not use its own `progress`, `checkpoint` or `check_stop` after this in the same `db()` block.
    If the job it asked for is itself, they would wait for each other; that fails after
    `runner.LONGEST_LOCK_WAIT`.

    A job about a file names its source and its target. A kind that is also started periodically never
    runs twice at the same time on one target, even with different dedupe keys. `exclusive_target`
    names that target when it is not `target_id`. `exclusive_key` replaces both this and the handler's
    `exclusive`: jobs with the same key, of any kind, never run at the same time.
    """
    handler = find_handler(kind)

    if handler is None:
        raise ValueError(f"No job handler is registered for {kind!r}")

    if not isinstance(payload, handler.payload):
        raise TypeError(f"{kind!r} takes a {handler.payload.__name__}")

    browser = current_browser() if requested_by.type == "owner" else None
    add_job = (
        insert(Job)
        .values(
            kind=kind,
            payload=payload.model_dump(mode="json"),
            dedupe_key=dedupe_key,
            exclusive_key=exclusive_key
            or _exclusive_key(handler, payload, exclusive_target or target_id or dedupe_key),
            resource=handler.resource,
            priority=priority,
            max_attempts=handler.max_attempts,
            run_after=run_after,
            correlation_id=correlation_id or current_correlation_id(),
            requested_by=_requester(requested_by),
            device_label=browser.label if browser else None,
            auth_session_id=browser.auth_session_id if browser else None,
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

        if active.state == "queued":
            _move_up(active, priority=priority, run_after=run_after, requested_by=requested_by)

        if _may_have_read_its_input(db, active):
            earlier_request = active.rerun_request or {}
            asked_by = correlation_id or current_correlation_id()

            active.rerun_requested_at = clock.now()
            active.rerun_request = {
                "requested_by": _requester(requested_by),
                "correlation_id": str(asked_by) if asked_by else None,
                "priority": min(priority, earlier_request.get("priority", priority)),
            }

        db.flush()

        return active


def _move_up(job: Job, *, priority: int, run_after: datetime | None, requested_by: Actor) -> None:
    """Asking again for work that waits must make it start no later than a new job would."""
    job.priority = min(job.priority, priority)
    is_retry_wait = job.error_code is not None

    if requested_by.type == "owner":
        job.run_after = run_after
        _stop_waiting(job)
        _make_it_the_owners(job)
    elif not is_retry_wait and job.run_after is not None:
        job.run_after = None if run_after is None else min(job.run_after, run_after)


def _make_it_the_owners(job: Job) -> None:
    """Its result is then written to the history and shown to the owner, whoever asked at first."""
    browser = current_browser()
    job.requested_by = OWNER.type
    job.device_label = browser.label if browser else job.device_label
    job.auth_session_id = browser.auth_session_id if browser else job.auth_session_id


def _stop_waiting(job: Job) -> None:
    """The mark of a source that does not answer stays: this job then goes to look, ahead of others."""
    if job.waiting_reason != NOT_ANSWERING:
        job.waiting_reason = None


def _may_have_read_its_input(db: Session, job: Job) -> bool:
    """Not true for a queued job that saved nothing: its next try reads everything again."""
    if job.attempts == 0:
        return False

    if job.state != "queued":
        return True

    remembered = select(JobCheckpoint.job_id).where(JobCheckpoint.job_id == job.id).limit(1)

    return db.scalar(remembered) is not None


def _exclusive_key(handler: JobHandler, payload: BaseModel, target: str) -> str | None:
    if handler.exclusive is not None:
        return handler.exclusive(payload)

    return f"{handler.kind}:{target}" if is_periodic(handler.kind) else None


# ---------------------------------------------------------------- steering
# Pausing and moving up leave no line in the history. Cancelling and trying again change how work ends,
# so `results` writes those.


def request_cancel(db: Session, job_id: UUID) -> Job:
    """A running job stops at its next `check_stop`. A finished job stays as it is."""
    job = _lock_job(db, job_id)
    # Also takes back a rerun that was asked for before.
    job.rerun_requested_at = None
    job.rerun_request = None

    if job.state in ("queued", "paused"):
        job.state = "cancelled"
        job.finished_at = clock.now()
        job.waiting_reason = None
        _name_who_stops(job)
        db.flush()
        record_end(db, job, after_attempt=False)
    elif job.state == "running" and job.cancel_requested_at is None:
        job.cancel_requested_at = clock.now()
        _name_who_stops(job)

    db.flush()
    return job


def _name_who_stops(job: Job) -> None:
    """For the entry about the stop: not the browser in which the work was asked for."""
    browser = current_browser()
    job.device_label = browser.label if browser else None
    job.auth_session_id = browser.auth_session_id if browser else None


def request_pause(db: Session, job_id: UUID) -> Job:
    """A running job pauses at its next `check_stop`."""
    job = _lock_job(db, job_id)

    if job.state not in ACTIVE_STATES:
        raise _wrong_state(job, "paused")

    if job.state == "queued":
        job.state = "paused"
    elif job.state == "running" and job.pause_requested_at is None:
        job.pause_requested_at = clock.now()

    db.flush()
    return job


def resume(db: Session, job_id: UUID) -> Job:
    """Also takes back a pause that a running job has not acted on yet."""
    job = _lock_job(db, job_id)

    if job.state not in ACTIVE_STATES:
        raise _wrong_state(job, "resumed")

    if job.state == "paused":
        job.state = "queued"

    job.pause_requested_at = None

    db.flush()
    return job


def retry(db: Session, job_id: UUID) -> Job:
    """Queues a failed or cancelled job again with fresh attempts. Its checkpoints are kept.

    A job that waits for its next automatic try starts right away. One that is already waiting or
    running for another reason stays as it is, so a second click does nothing.
    """
    job = _lock_job(db, job_id)

    if job.state in ("succeeded", "paused"):
        raise _wrong_state(job, "retried")

    waits_for_automatic_retry = (
        job.state == "queued"
        and job.run_after is not None
        and (job.error_code is not None or job.waiting_reason is not None)
    )

    if waits_for_automatic_retry:
        job.run_after = None
        _stop_waiting(job)
        _make_it_the_owners(job)
    elif job.state in ("failed", "cancelled"):
        if db.scalars(_active_jobs(job.kind, job.dedupe_key)).one_or_none() is not None:
            raise _already_active()

        _queue_with_fresh_attempts(db, [job])
    else:
        return job

    db.flush()
    return job


def retry_failed(db: Session, source_id: UUID, *, kind: str | None = None) -> int:
    """Tries all failed work of a source again, or only one kind of it. Returns how many jobs.

    These are the same jobs that `work_by_source` counts as failed.
    """
    statement = (
        select(Job)
        .where(Job.source_id == source_id, needs_attention())
        .order_by(Job.id)
        .with_for_update(key_share=True, of=Job)
        .execution_options(populate_existing=True)
    )

    if kind is not None:
        statement = statement.where(Job.kind == kind)

    jobs = db.scalars(statement).all()

    if not jobs:
        return 0

    _queue_with_fresh_attempts(db, jobs)

    return len(jobs)


def set_priority(db: Session, job_id: UUID, priority: int) -> Job:
    """Lower runs first. A job that already runs only uses it if it is queued again."""
    job = _lock_job(db, job_id)

    if job.state not in ACTIVE_STATES:
        raise _wrong_state(job, "moved in the queue")

    job.priority = priority
    db.flush()
    return job


def _queue_with_fresh_attempts(db: Session, jobs: Sequence[Job]) -> None:
    try:
        with db.begin_nested():
            for job in jobs:
                handler = find_handler(job.kind)

                job.state = "queued"
                job.max_attempts = job.attempts + (handler.max_attempts if handler else 1)
                job.run_after = None
                job.cancel_requested_at = None
                job.pause_requested_at = None
                job.error_code = None
                job.error_detail = None
                job.finished_at = None
                job.waiting_reason = None
                _make_it_the_owners(job)
                record_retry(db, job)
    except IntegrityError as error:
        # The same work was queued by someone else after the caller looked.
        raise _already_active() from error


def wake_waiting(db: Session, source_id: UUID) -> int:
    """Starts the work that waits for this source. Call it when the source can be reached again."""
    woken = db.scalars(
        update(Job)
        .where(Job.source_id == source_id, Job.state == "queued", Job.waiting_reason.is_not(None))
        .values(run_after=None, waiting_reason=None)
        .returning(Job.id)
    ).all()

    return len(woken)


def go_first(db: Session, target_ids: Collection[str]) -> int:
    """Moves the waiting picture work of the files on the owner's screen forward."""
    moved = db.scalars(
        update(Job)
        .where(
            Job.target_id.in_(target_ids),
            Job.kind.in_(PICTURE_KINDS),
            Job.state == "queued",
            Job.priority > VISIBLE_PRIORITY,
        )
        .values(priority=VISIBLE_PRIORITY)
        .returning(Job.id)
    ).all()

    return len(moved)


# ---------------------------------------------------------------- reading


@dataclass(frozen=True)
class FailureReason:
    code: str
    # The sentence of one of these jobs; others with the same code may name another detail.
    detail: str | None
    jobs: int


@dataclass
class KindOfWork:
    """The unfinished and failed jobs of one kind, for one source."""

    kind: str
    waiting: int = 0
    running: int = 0
    paused: int = 0
    failed: int = 0
    failures: list[FailureReason] = field(default_factory=list)


def needs_attention() -> ColumnElement[bool]:
    """A failed job, unless the same work is being done again or has ended again since.

    So of several failures of the same work, only the one that ended last counts.
    """
    other = aliased(Job)
    ended_later = and_(
        other.state.in_(("succeeded", "failed")),
        # Not `created_at`: trying an old job again reuses its row.
        tuple_(other.finished_at, other.id) > tuple_(Job.finished_at, Job.id),
    )
    comes_again = other.state.in_(("queued", "running"))
    is_repeated = and_(other.kind == Job.kind, other.id != Job.id, or_(comes_again, ended_later))

    return and_(
        Job.state == "failed",
        ~exists().where(is_repeated, other.dedupe_key == Job.dedupe_key),
        # While this one is paused, the failed job cannot be queued: only one of them may be active.
        ~exists().where(other.kind == Job.kind, other.dedupe_key == Job.dedupe_key, other.state == "paused"),
        # Each run of a periodic job has its own dedupe key. The exclusive key alone does not mean the
        # same work: different work on one dataset may share it.
        ~exists().where(is_repeated, other.exclusive_key == Job.exclusive_key, other.payload == Job.payload),
    )


def work_by_source(db: Session, source_ids: Collection[UUID] | None = None) -> dict[UUID, list[KindOfWork]]:
    """What is waiting, running, paused and failed per source, grouped by kind.

    A source without such work is left out. Failed jobs can be listed with `needs_attention` and
    tried again with `retry` or `retry_failed`.
    """
    counted = or_(Job.state.in_(ACTIVE_STATES), needs_attention())
    counts = (
        select(Job.source_id, Job.kind, Job.state, func.count())
        .where(Job.source_id.is_not(None), counted)
        .group_by(Job.source_id, Job.kind, Job.state)
        .order_by(Job.source_id, Job.kind)
    )
    failures = (
        select(Job.source_id, Job.kind, Job.error_code, func.max(Job.error_detail), func.count())
        .where(Job.source_id.is_not(None), needs_attention())
        .group_by(Job.source_id, Job.kind, Job.error_code)
        .order_by(func.count().desc(), Job.error_code)
    )

    if source_ids is not None:
        counts = counts.where(Job.source_id.in_(source_ids))
        failures = failures.where(Job.source_id.in_(source_ids))

    work: dict[tuple[UUID, str], KindOfWork] = {}

    for source_id, kind, state, number in db.execute(counts):
        assert source_id is not None
        of_kind = work.setdefault((source_id, kind), KindOfWork(kind))

        if state == "queued":
            of_kind.waiting = number
        elif state == "running":
            of_kind.running = number
        elif state == "paused":
            of_kind.paused = number

    for source_id, kind, code, detail, number in db.execute(failures):
        assert source_id is not None
        of_kind = work.setdefault((source_id, kind), KindOfWork(kind))
        of_kind.failures.append(FailureReason(code or "unknown", detail, number))
        # Added up here, so the total always fits the reasons.
        of_kind.failed += number

    by_source: dict[UUID, list[KindOfWork]] = {}

    for (source_id, _kind), of_kind in work.items():
        by_source.setdefault(source_id, []).append(of_kind)

    return by_source


def find_jobs(
    db: Session,
    *,
    limit: int,
    before: UUID | None = None,
    states: Collection[JobState] = (),
    kind: str | None = None,
    source_id: UUID | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    only_needing_attention: bool = False,
    only_asked_by_owner: bool = False,
    ended_after: datetime | None = None,
) -> Sequence[Job]:
    """The newest jobs first. `before` is the id of the last job of the previous page."""
    # Ids are made in order of time, so they sort like `created_at`.
    statement = select(Job).order_by(Job.id.desc()).limit(limit)

    if before is not None:
        statement = statement.where(Job.id < before)

    if states:
        statement = statement.where(Job.state.in_(states))

    if only_needing_attention:
        statement = statement.where(needs_attention())

    if only_asked_by_owner:
        statement = statement.where(Job.requested_by == OWNER.type)

    if ended_after is not None:
        statement = statement.where(Job.finished_at > ended_after)

    for column, wanted in (
        (Job.kind, kind),
        (Job.source_id, source_id),
        (Job.target_type, target_type),
        (Job.target_id, target_id),
    ):
        if wanted is not None:
            statement = statement.where(column == wanted)

    return db.scalars(statement).all()


def jobs_ahead(db: Session, jobs: Sequence[Job]) -> dict[UUID, int]:
    """For each job that waits for its turn: how many of its resource run or start before it.

    Jobs that run, wait for later or are not queued are left out. Counts no further than `MOST_AHEAD`.
    """
    other = aliased(Job)
    starts_before = or_(
        other.state == "running",
        and_(
            other.state == "queued",
            or_(other.run_after.is_(None), other.run_after <= func.clock_timestamp()),
            tuple_(other.priority, other.created_at, other.id) < tuple_(Job.priority, Job.created_at, Job.id),
        ),
    )
    counted = (
        select(other.id)
        .where(other.resource == Job.resource, other.id != Job.id, starts_before)
        .correlate(Job)
        .limit(MOST_AHEAD)
        .subquery()
    )
    ahead = select(func.count()).select_from(counted).scalar_subquery()
    statement = select(Job.id, ahead.label("ahead")).where(
        Job.id.in_([job.id for job in jobs]),
        Job.state == "queued",
        or_(Job.run_after.is_(None), Job.run_after <= func.clock_timestamp()),
    )

    return {row.id: row.ahead for row in db.execute(statement)}


def get_job(db: Session, job_id: UUID) -> Job:
    job = db.get(Job, job_id)

    if job is None:
        raise _not_found()

    return job


def attempts_of(db: Session, job_id: UUID) -> Sequence[JobAttempt]:
    return db.scalars(select(JobAttempt).where(JobAttempt.job_id == job_id).order_by(JobAttempt.number)).all()


# ---------------------------------------------------------------- helpers


def _active_jobs(kind: str, dedupe_key: str) -> Select[Job]:
    """At most one, by the partial unique index."""
    return select(Job).where(Job.kind == kind, Job.dedupe_key == dedupe_key, Job.state.in_(ACTIVE_STATES))


def _lock_job(db: Session, job_id: UUID) -> Job:
    # The worker changes jobs too: lock the row and drop any older copy this session holds.
    statement = select(Job).where(Job.id == job_id).with_for_update(key_share=True)
    job = db.scalars(statement.execution_options(populate_existing=True)).one_or_none()

    if job is None:
        raise _not_found()

    return job


def _not_found() -> NotFound:
    return NotFound("This job does not exist.", code="job_not_found")


def _already_active() -> Conflict:
    return Conflict("The same work is already waiting or running.", code="job_already_active")


def _wrong_state(job: Job, action: str) -> Conflict:
    return Conflict(f"A job that is {job.state} cannot be {action}.", code="job_wrong_state")


def _requester(actor: Actor) -> str:
    return actor.type if actor.label is None else f"{actor.type}:{actor.label}"
