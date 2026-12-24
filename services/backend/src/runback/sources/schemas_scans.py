"""What the sources API sends and accepts about scans."""

from datetime import datetime
from typing import Self
from uuid import UUID

from pydantic import BaseModel

from runback.jobs.models import Job, JobState
from runback.sources.models import (
    ScanError,
    ScanRun,
    ScanState,
)


class ScanJobOut(BaseModel):
    id: UUID
    state: JobState
    files_seen: int | None
    started_at: datetime | None

    @classmethod
    def of(cls, job: Job) -> Self:
        files = None if job.progress_done is None else int(job.progress_done)

        return cls(id=job.id, state=job.state, files_seen=files, started_at=job.started_at)


class ScanRunOut(BaseModel):
    id: UUID
    dataset_id: UUID
    state: ScanState
    trigger: str
    started_at: datetime
    finished_at: datetime | None
    seen_directories: int
    seen_files: int
    added: int
    changed: int
    missing: int
    moved: int
    error_count: int
    skipped_links: int

    @classmethod
    def of(cls, run: ScanRun) -> Self:
        return cls(
            id=run.id,
            dataset_id=run.dataset_id,
            state=run.state,
            trigger=run.trigger,
            started_at=run.started_at,
            finished_at=run.finished_at,
            seen_directories=run.seen_directories,
            seen_files=run.seen_files,
            added=run.added,
            changed=run.changed,
            missing=run.missing,
            moved=run.moved,
            error_count=run.error_count,
            skipped_links=len((run.detail or {}).get("skipped", ())),
        )


class ScanErrorOut(BaseModel):
    relative_path: str
    code: str
    detail: str | None

    @classmethod
    def of(cls, error: ScanError) -> Self:
        return cls(relative_path=error.relative_path, code=error.code, detail=error.detail)


class ScanAsk(BaseModel):
    """What to scan: one source, one dataset, the dataset around a file or folder, or everything."""

    source_id: UUID | None = None
    dataset_id: UUID | None = None
    entry_id: UUID | None = None
