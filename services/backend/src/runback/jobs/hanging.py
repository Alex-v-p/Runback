"""Work on a share that does not answer: when it counts as such, and what then waits for it.

A read on a hanging share never returns, and the thread that asked cannot be ended. When work hangs, the
source's own folder is read (`answering`). If that answers, only this work is to blame and uses up a try.
If not, all work of the source waits, and one job at a time looks whether it answers again: the one that
hung longest ago or never. Work that names no source, such as a scan of everything, is only held together
with the same work.
"""

from datetime import timedelta
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, func, or_, select, update
from sqlalchemy.orm import Session, aliased

from runback.jobs.models import Job, JobAttempt
from runback.sources.models import Source

STALLED = "stalled"
# Why a job waits. The one job that runs to try the source keeps it until the source answers.
NOT_ANSWERING = "source_not_answering"
# From then on it is no accident, and starting the worker again does not help.
MANY_STALLS = 3

RETRY_AFTER_STALL = timedelta(hours=1)
# While a thread is known to hang there still, nobody else needs to try.
HOLD_WHILE_HANGING = timedelta(minutes=10)
# The jobs that hung look after the others, the latest last. Moments and not an order, so that a job
# that cannot start for another reason keeps nobody waiting for long.
BETWEEN_LOOKS = timedelta(minutes=5)
MOST_TURNS = 6

# Reasons that a scan can take away by finding the source healthy.
AWAY_REASONS = ("source_offline", "source_denied")


def must_stay_back() -> ColumnElement[bool]:
    """Whether a `Job` that is due must leave its source alone for now."""
    other = aliased(Job)
    same_share = or_(
        other.source_id == Job.source_id,
        and_(
            other.source_id.is_(None),
            Job.source_id.is_(None),
            other.kind == Job.kind,
            other.payload == Job.payload,
        ),
    )
    is_trying = other.state == "running"
    is_held = and_(other.state == "queued", other.run_after > func.clock_timestamp())

    return exists().where(
        other.waiting_reason == NOT_ANSWERING,
        other.id != Job.id,
        same_share,
        or_(is_trying, and_(is_held, Job.waiting_reason.is_distinct_from(NOT_ANSWERING))),
    )


def stalls_in_a_row(db: Session, job: Job) -> int:
    """How often work on this share hung since any of it last succeeded."""
    of_share = select(JobAttempt).join(Job, Job.id == JobAttempt.job_id).where(*_same_share(job)).subquery()
    last_success = select(func.max(of_share.c.finished_at)).where(of_share.c.outcome == "succeeded")

    return (
        db.scalar(
            select(func.count())
            .select_from(of_share)
            .where(
                of_share.c.error_code == STALLED,
                of_share.c.finished_at > func.coalesce(last_success.scalar_subquery(), func.to_timestamp(0)),
            )
        )
        or 0
    )


def hold(db: Session, job: Job, pause: timedelta, *, include_new: bool = True) -> None:
    """Makes the queued work on this share wait at least this long. Or only what is held already."""
    last_stall = (
        select(func.max(JobAttempt.finished_at))
        .where(JobAttempt.job_id == Job.id, JobAttempt.error_code == STALLED)
        .correlate(Job)
        .scalar_subquery()
    )
    hung = (
        select(Job.id, last_stall.label("last_stall"))
        .where(*_same_share(job), Job.state == "queued")
        .subquery()
    )
    turns = (
        select(hung.c.id, func.row_number().over(order_by=(hung.c.last_stall, hung.c.id)).label("turn"))
        .where(hung.c.last_stall.is_not(None))
        .subquery()
    )
    turn = select(turns.c.turn).where(turns.c.id == Job.id).correlate(Job).scalar_subquery()
    until = func.clock_timestamp() + pause + BETWEEN_LOOKS * func.least(func.coalesce(turn, 0), MOST_TURNS)
    db.execute(
        update(Job)
        .where(
            *_same_share(job),
            Job.state == "queued",
            # The owner may have asked to look right now.
            or_(Job.waiting_reason.is_distinct_from(NOT_ANSWERING), Job.run_after.is_not(None)),
            *(() if include_new else (Job.waiting_reason == NOT_ANSWERING,)),
        )
        .values(waiting_reason=NOT_ANSWERING, run_after=func.greatest(Job.run_after, until))
        .execution_options(synchronize_session=False)
    )


def wake(db: Session, job: Job) -> None:
    """The share answers again."""
    db.execute(
        update(Job)
        .where(*_same_share(job), Job.state == "queued", Job.waiting_reason == NOT_ANSWERING)
        .values(waiting_reason=None, run_after=None)
        .execution_options(synchronize_session=False)
    )


def still_hangs(db: Session, job_id: UUID) -> None:
    """A thread that had this job still hangs, so its share does not answer yet.

    Holds nothing that was woken meanwhile: after a share was mounted anew, the thread never comes back.
    """
    job = db.get(Job, job_id)

    if job is None:
        return

    if job.source_id is not None and not _is_in_use(db, job.source_id):
        # Its work can never be done now, and must get the chance to say so.
        wake(db, job)
    else:
        hold(db, job, HOLD_WHILE_HANGING, include_new=False)


def folders_to_ask(db: Session, job_id: UUID) -> list[str]:
    """The folders of the sources in use that this job may hang on."""
    job = db.get_one(Job, job_id)
    in_use = select(Source.root_path).where(Source.enabled, Source.removed_at.is_(None))

    if job.source_id is not None:
        in_use = in_use.where(Source.id == job.source_id)

    return list(db.scalars(in_use.order_by(Source.id)))


def answers_again(db: Session, job_id: UUID) -> None:
    job = db.get(Job, job_id)

    if job is not None:
        wake(db, job)


def wake_work_of_healthy_sources(db: Session) -> int:
    """For a wake-up that was missed: the source was found healthy after the job last looked."""
    last_look = (
        select(func.max(JobAttempt.finished_at))
        .where(JobAttempt.job_id == Job.id)
        .correlate(Job)
        .scalar_subquery()
    )
    woken = db.scalars(
        update(Job)
        .where(
            Job.state == "queued",
            Job.waiting_reason.in_(AWAY_REASONS),
            Job.source_id == Source.id,
            Source.health == "healthy",
            Source.health_checked_at > last_look,
        )
        .values(waiting_reason=None, run_after=None)
        .returning(Job.id)
        .execution_options(synchronize_session=False)
    ).all()

    return len(woken)


def _same_share(job: Job) -> tuple[ColumnElement[bool], ...]:
    if job.source_id is not None:
        return (Job.source_id == job.source_id,)

    return (Job.source_id.is_(None), Job.kind == job.kind, Job.payload == job.payload)


def _is_in_use(db: Session, source_id: UUID) -> bool:
    in_use = select(Source.id).where(Source.id == source_id, Source.enabled, Source.removed_at.is_(None))

    return db.scalar(in_use) is not None
