"""Removes finished jobs that nothing needs any more, with their attempts and checkpoints.

The history keeps its own entries, so it loses nothing. A job is only removed when the same work ended
again since. So a failed job that can be tried again stays, and so does the latest success of every
kind of work, by which others tell that an earlier failure is settled.
"""

from datetime import timedelta

from sqlalchemy import and_, delete, exists, func, or_, select
from sqlalchemy.orm import Session, aliased

from runback.core import clock
from runback.jobs.models import Job, JobAttempt, JobCheckpoint

KEEP_FINISHED_JOBS = timedelta(days=14)
# PostgreSQL takes at most 65,535 values in one statement, and short transactions hold up nobody.
JOBS_PER_STEP = 5_000


def remove_old_jobs(db: Session) -> int:
    """Removes a limited number of them and returns how many went. Call it until that is 0."""
    # Only a finished job that is saved as done has no use for what it remembered for a next try.
    db.execute(
        delete(JobCheckpoint).where(JobCheckpoint.job_id.in_(select(Job.id).where(Job.state == "succeeded")))
    )

    latest = (
        select(
            Job.kind,
            Job.payload,
            func.max(Job.finished_at).filter(Job.state == "succeeded").label("succeeded_at"),
            func.max(Job.finished_at).filter(Job.state.in_(("succeeded", "failed"))).label("ended_at"),
        )
        .where(Job.finished_at.is_not(None))
        .group_by(Job.kind, Job.payload)
        .subquery()
    )
    child = aliased(Job)
    old = db.scalars(
        select(Job.id)
        .join(latest, and_(latest.c.kind == Job.kind, latest.c.payload == Job.payload))
        .where(
            Job.finished_at < clock.now() - KEEP_FINISHED_JOBS,
            or_(
                and_(Job.state == "succeeded", Job.finished_at < latest.c.succeeded_at),
                and_(Job.state.in_(("failed", "cancelled")), Job.finished_at < latest.c.ended_at),
            ),
            # A job that others were started by stays as long as they do.
            ~exists().where(child.parent_id == Job.id),
        )
        .limit(JOBS_PER_STEP)
        # The owner may be trying one of them again right now.
        .with_for_update(skip_locked=True, of=Job)
    ).all()

    if not old:
        return 0

    db.execute(delete(JobCheckpoint).where(JobCheckpoint.job_id.in_(old)))
    db.execute(delete(JobAttempt).where(JobAttempt.job_id.in_(old)))
    db.execute(delete(Job).where(Job.id.in_(old)))

    return len(old)
