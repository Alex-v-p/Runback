"""The background work per source: what waits, what runs, what failed and why, and trying it again.

The jobs service counts and retries. This module adds which file each failure is about.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.core.errors import Conflict, NotFound
from runback.jobs import service as jobs_service
from runback.jobs.models import Job
from runback.sources.models import Entry, Source

FAILURES_SHOWN_PER_KIND = 50


@dataclass(frozen=True)
class FailedJob:
    job_id: UUID
    error_code: str | None
    error_detail: str | None
    failed_at: datetime | None
    entry_id: UUID | None
    # The file the work was about, when there is one.
    file_name: str | None


@dataclass
class WorkOfKind:
    kind: str
    waiting: int = 0
    running: int = 0
    paused: int = 0
    failed: int = 0
    failures: list[FailedJob] = field(default_factory=list)


def work_by_source(db: Session, source_ids: Sequence[UUID]) -> dict[UUID, list[WorkOfKind]]:
    """Counts only; `failures` stays empty."""
    return {
        source_id: [
            WorkOfKind(
                kind=of_kind.kind,
                waiting=of_kind.waiting,
                running=of_kind.running,
                paused=of_kind.paused,
                failed=of_kind.failed,
            )
            for of_kind in kinds
        ]
        for source_id, kinds in jobs_service.work_by_source(db, source_ids).items()
    }


def work_of_source(db: Session, source_id: UUID) -> list[WorkOfKind]:
    """With the latest failures of every kind."""
    kinds = work_by_source(db, [source_id]).get(source_id, [])

    for of_kind in kinds:
        if of_kind.failed:
            jobs = db.scalars(
                select(Job)
                .where(Job.source_id == source_id, Job.kind == of_kind.kind, jobs_service.needs_attention())
                .order_by(Job.finished_at.desc(), Job.id.desc())
                .limit(FAILURES_SHOWN_PER_KIND)
            ).all()
            of_kind.failures = _with_files(db, source_id, jobs)

    return kinds


def retry_failed(db: Session, source_id: UUID, *, job_id: UUID | None = None, kind: str | None = None) -> int:
    """One job, all of one kind, or all failed work of the source. Returns how many wait again."""
    if db.get(Source, source_id) is None:
        raise NotFound("This source does not exist.", code="source_not_found")

    if job_id is None:
        return jobs_service.retry_failed(db, source_id, kind=kind)

    failed = select(Job.id).where(
        Job.id == job_id, Job.source_id == source_id, jobs_service.needs_attention()
    )

    if kind is not None:
        failed = failed.where(Job.kind == kind)

    if db.scalar(failed) is None:
        raise Conflict("This work is not waiting for another try any more.", code="job_not_failed")

    jobs_service.retry(db, job_id)

    return 1


def _with_files(db: Session, source_id: UUID, jobs: Sequence[Job]) -> list[FailedJob]:
    entry_ids = _ids(jobs, "entry")
    content_ids = _ids(jobs, "content")
    entries = db.scalars(
        select(Entry)
        .where(
            Entry.source_id == source_id,
            Entry.id.in_(entry_ids) | Entry.content_id.in_(content_ids),
            Entry.joined_into_id.is_(None),
        )
        # Present ones last, so they win below.
        .order_by(Entry.presence, Entry.id)
    ).all()
    by_target = {str(entry.content_id): entry for entry in entries}
    by_target.update({str(entry.id): entry for entry in entries})

    return [
        FailedJob(
            job_id=job.id,
            error_code=job.error_code,
            error_detail=job.error_detail,
            failed_at=job.finished_at,
            entry_id=entry.id if entry else None,
            file_name=entry.name if entry else None,
        )
        for job in jobs
        for entry in [by_target.get(job.target_id or "")]
    ]


def _ids(jobs: Sequence[Job], target_type: str) -> list[UUID]:
    return [UUID(job.target_id) for job in jobs if job.target_type == target_type and job.target_id]
