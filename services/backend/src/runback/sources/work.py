"""The background work per source: what waits, what runs, what failed and why, and trying it again.

The jobs service counts and retries. This module adds which file each failure is about, and leaves out
a failed scan of one source when a scan of the whole library succeeded since: that did the same work.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, func, select, tuple_
from sqlalchemy.orm import Session, aliased

from runback.core.errors import Conflict, NotFound
from runback.jobs import service as jobs_service
from runback.jobs.models import Job
from runback.sources.models import Entry, Source
from runback.sources.scan_requests import SCAN_KIND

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
    settled_scans = _count_settled_scans(db, source_ids)
    work: dict[UUID, list[WorkOfKind]] = {}

    for source_id, kinds in jobs_service.work_by_source(db, source_ids).items():
        for of_kind in kinds:
            settled = settled_scans.get(source_id, 0) if of_kind.kind == SCAN_KIND else 0
            counted = WorkOfKind(
                kind=of_kind.kind,
                waiting=of_kind.waiting,
                running=of_kind.running,
                paused=of_kind.paused,
                failed=of_kind.failed - settled,
            )

            if counted.waiting or counted.running or counted.paused or counted.failed:
                work.setdefault(source_id, []).append(counted)

    return work


def work_of_source(db: Session, source_id: UUID) -> list[WorkOfKind]:
    """With the latest failures of every kind."""
    kinds = work_by_source(db, [source_id]).get(source_id, [])

    for of_kind in kinds:
        if of_kind.failed:
            jobs = db.scalars(
                select(Job)
                .where(Job.source_id == source_id, Job.kind == of_kind.kind, _needs_attention())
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
        if not _count_settled_scans(db, [source_id]):
            return jobs_service.retry_failed(db, source_id, kind=kind)

        # The jobs service would also start the settled scan again, so it only gets the other kinds.
        failed_kinds = [
            of_kind.kind for of_kind in work_by_source(db, [source_id]).get(source_id, []) if of_kind.failed
        ]

        return sum(
            jobs_service.retry_failed(db, source_id, kind=failed_kind)
            for failed_kind in failed_kinds
            if kind in (None, failed_kind)
        )

    failed = select(Job.id).where(Job.id == job_id, Job.source_id == source_id, _needs_attention())

    if kind is not None:
        failed = failed.where(Job.kind == kind)

    if db.scalar(failed) is None:
        raise Conflict("This work is not waiting for another try any more.", code="job_not_failed")

    jobs_service.retry(db, job_id)

    return 1


def _needs_attention() -> ColumnElement[bool]:
    return and_(jobs_service.needs_attention(), ~_is_settled_scan())


def _is_settled_scan() -> ColumnElement[bool]:
    """A scan of one source, when a later scan of the whole library succeeded.

    The scans of one source share a dedupe key, so at most one of them needs attention at a time.
    """
    later = aliased(Job)

    return and_(
        Job.kind == SCAN_KIND,
        Job.source_id.is_not(None),
        exists().where(
            later.kind == SCAN_KIND,
            later.state == "succeeded",
            func.jsonb_array_length(later.payload["source_ids"]) == 0,
            func.jsonb_array_length(later.payload["dataset_ids"]) == 0,
            tuple_(later.finished_at, later.id) > tuple_(Job.finished_at, Job.id),
        ),
    )


def _count_settled_scans(db: Session, source_ids: Sequence[UUID]) -> dict[UUID, int]:
    rows = db.execute(
        select(Job.source_id, func.count())
        .where(Job.source_id.in_(source_ids), jobs_service.needs_attention(), _is_settled_scan())
        .group_by(Job.source_id)
    )

    return {source_id: number for source_id, number in rows if source_id is not None}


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
