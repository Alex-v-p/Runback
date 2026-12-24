from collections.abc import Sequence
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import AwareDatetime
from sqlalchemy.orm import Session

from runback.core.db import DbSession
from runback.core.errors import InvalidRequest
from runback.core.pagination import Page, PageCursor, PageLimit, decode_cursor, encode_cursor
from runback.jobs import service
from runback.jobs.models import Job, JobState
from runback.jobs.schemas import (
    FailedWork,
    JobAttemptView,
    JobDetail,
    JobPriority,
    JobSummary,
    MovedJobs,
    RetriedJobs,
    VisibleFiles,
)

router = APIRouter(prefix="/jobs", tags=["jobs"])

# Names the list and its order, so a cursor of another list is refused.
CURSOR_NAME = "jobs:newest"


@router.get("")
def list_jobs(
    db: DbSession,
    state: Annotated[list[JobState] | None, Query(description="Any of these states.")] = None,
    kind: str | None = None,
    source_id: UUID | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    needs_attention: Annotated[
        bool, Query(description="Only failed jobs whose work was not started again since.")
    ] = False,
    asked_by_owner: Annotated[bool, Query(description="Only work the owner asked for.")] = False,
    ended_after: Annotated[
        AwareDatetime | None, Query(description="Only jobs that ended after this moment.")
    ] = None,
    cursor: PageCursor = None,
    limit: PageLimit = 50,
) -> Page[JobSummary]:
    """The newest jobs first."""
    # One more than asked for, to know whether there is a next page.
    jobs = service.find_jobs(
        db,
        limit=limit + 1,
        before=_last_job_id(cursor),
        states=state or (),
        kind=kind,
        source_id=source_id,
        target_type=target_type,
        target_id=target_id,
        only_needing_attention=needs_attention,
        only_asked_by_owner=asked_by_owner,
        ended_after=ended_after,
    )
    shown = jobs[:limit]

    return Page(
        items=_summaries(db, shown),
        next_cursor=encode_cursor([CURSOR_NAME, str(shown[-1].id)]) if len(jobs) > limit else None,
    )


@router.get("/{job_id}")
def get_job(db: DbSession, job_id: UUID) -> JobDetail:
    job = service.get_job(db, job_id)
    attempts = service.attempts_of(db, job_id)

    return JobDetail(
        job=_summary(db, job),
        result=job.result,
        attempts=[JobAttemptView.model_validate(attempt) for attempt in attempts],
    )


@router.post("/retry-failed")
def retry_failed_jobs(db: DbSession, work: FailedWork) -> RetriedJobs:
    """Tries all failed work of a source again, or one kind of it."""
    return RetriedJobs(jobs=service.retry_failed(db, work.source_id, kind=work.kind))


@router.post("/go-first")
def move_visible_files_first(db: DbSession, files: VisibleFiles) -> MovedJobs:
    """Makes the pictures of the files on screen before those of other files."""
    return MovedJobs(jobs=service.go_first(db, [str(target_id) for target_id in files.target_ids]))


@router.post("/{job_id}/pause")
def pause_job(db: DbSession, job_id: UUID) -> JobSummary:
    """A running job finishes the part it is working on first."""
    return _summary(db, service.request_pause(db, job_id))


@router.post("/{job_id}/resume")
def resume_job(db: DbSession, job_id: UUID) -> JobSummary:
    return _summary(db, service.resume(db, job_id))


@router.post("/{job_id}/cancel")
def cancel_job(db: DbSession, job_id: UUID) -> JobSummary:
    """A running job stops soon after. A finished job stays as it is."""
    return _summary(db, service.request_cancel(db, job_id))


@router.post("/{job_id}/retry")
def retry_job(db: DbSession, job_id: UUID) -> JobSummary:
    """Starts a failed or cancelled job again. Parts that were finished are kept."""
    return _summary(db, service.retry(db, job_id))


@router.put("/{job_id}/priority")
def set_job_priority(db: DbSession, job_id: UUID, wanted: JobPriority) -> JobSummary:
    return _summary(db, service.set_priority(db, job_id, wanted.priority))


def _summary(db: Session, job: Job) -> JobSummary:
    return _summaries(db, [job])[0]


def _summaries(db: Session, jobs: Sequence[Job]) -> list[JobSummary]:
    ahead = service.jobs_ahead(db, jobs)

    return [
        JobSummary.model_validate(job).model_copy(
            update={
                "ahead": ahead.get(job.id),
                # A running job keeps it while it looks whether its source answers again.
                "waiting_reason": None if job.state == "running" else job.waiting_reason,
            }
        )
        for job in jobs
    ]


def _last_job_id(cursor: str | None) -> UUID | None:
    if cursor is None:
        return None

    name, value = decode_cursor(cursor, length=2)

    try:
        if name != CURSOR_NAME:
            raise ValueError("a cursor of another list")

        return UUID(str(value))
    except ValueError as error:
        raise InvalidRequest(
            "This page link is no longer valid. Open the list again.", code="invalid_cursor"
        ) from error
