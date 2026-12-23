"""The background work per source: what waits, what runs, what failed and why, and trying it again.

Reads the job table directly, because the lists on the sources page join it with files.
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, func, select
from sqlalchemy.orm import Session, aliased

from runback.activity.service import OWNER, record
from runback.core.errors import Conflict, NotFound
from runback.jobs.models import ACTIVE_STATES, Job
from runback.jobs.service import retry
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
    work: dict[UUID, dict[str, WorkOfKind]] = defaultdict(dict)
    counts = db.execute(
        select(Job.source_id, Job.kind, Job.state, func.count())
        .where(Job.source_id.in_(source_ids), Job.state.in_(ACTIVE_STATES) | _is_open_failure())
        .group_by(Job.source_id, Job.kind, Job.state)
        .order_by(Job.kind)
    )

    for source_id, kind, state, count in counts:
        assert source_id is not None
        of_kind = work[source_id].setdefault(kind, WorkOfKind(kind))
        setattr(of_kind, "waiting" if state == "queued" else state, count)

    return {source_id: list(kinds.values()) for source_id, kinds in work.items()}


def work_of_source(db: Session, source_id: UUID) -> list[WorkOfKind]:
    """With the latest failures of every kind."""
    kinds = work_by_source(db, [source_id]).get(source_id, [])

    for of_kind in kinds:
        if of_kind.failed:
            jobs = db.scalars(
                select(Job)
                .where(Job.source_id == source_id, Job.kind == of_kind.kind, _is_open_failure())
                .order_by(Job.finished_at.desc(), Job.id.desc())
                .limit(FAILURES_SHOWN_PER_KIND)
            ).all()
            of_kind.failures = _with_files(db, source_id, jobs)

    return kinds


def retry_failed(db: Session, source_id: UUID, *, job_id: UUID | None = None, kind: str | None = None) -> int:
    """One job, all of one kind, or all failed work of the source. Returns how many wait again."""
    source = db.get(Source, source_id)

    if source is None:
        raise NotFound("This source does not exist.", code="source_not_found")

    failed = select(Job.id).where(Job.source_id == source_id, _is_open_failure()).order_by(Job.created_at)

    if job_id is not None:
        failed = failed.where(Job.id == job_id)

    if kind is not None:
        failed = failed.where(Job.kind == kind)

    job_ids = db.scalars(failed).all()

    if job_id is not None and not job_ids:
        raise Conflict("This work is not waiting for another try any more.", code="job_not_failed")

    if not job_ids:
        return 0

    record(
        db,
        actor=OWNER,
        action="job.retried",
        target_type="source",
        target_id=source.id,
        target_label=source.display_name,
        outcome="pending",
        summary=f"Asked to try {_items(len(job_ids))} of {source.display_name} again",
        changes={"kind": kind, "job_ids": job_ids[:FAILURES_SHOWN_PER_KIND]},
        source="sources",
    )

    # Last: this locks the jobs until the transaction ends.
    for failed_id in job_ids:
        retry(db, failed_id)

    return len(job_ids)


def _is_open_failure() -> ColumnElement[bool]:
    """Failed, and the same work was not asked for again since."""
    newer = aliased(Job)

    return and_(
        Job.state == "failed",
        ~exists().where(
            newer.kind == Job.kind, newer.dedupe_key == Job.dedupe_key, newer.created_at > Job.created_at
        ),
    )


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


def _items(count: int) -> str:
    return "1 failed item" if count == 1 else f"{count} failed items"
