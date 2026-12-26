"""What the API sends and accepts about sources and their work.

No field holds an address or path outside the app.
"""

from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from runback.sources.contracts import RootState
from runback.sources.models import (
    Health,
    SourceOrigin,
)
from runback.sources.overview import DatasetOverview, SourceOverview
from runback.sources.registration import AvailableFolder
from runback.sources.schemas_questions import ScanQuestionOut, question_out
from runback.sources.schemas_scans import ScanJobOut, ScanRunOut
from runback.sources.work import WorkOfKind

SourceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class DatasetOut(BaseModel):
    id: UUID
    relative_path: str
    display_name: str
    year: int | None
    health: Health
    health_detail: str | None
    health_checked_at: datetime | None
    last_seen_healthy_at: datetime | None
    last_complete_scan_at: datetime | None
    files: int
    folders: int
    hidden_files: int
    growing_files: int
    unreadable: int
    missing_files: int
    last_scan: ScanRunOut | None
    question: ScanQuestionOut | None

    @classmethod
    def of(cls, item: DatasetOverview) -> Self:
        dataset, counts = item.dataset, item.counts

        return cls(
            id=dataset.id,
            relative_path=dataset.relative_path,
            display_name=dataset.display_name,
            year=dataset.year,
            health=dataset.health,
            health_detail=dataset.health_detail,
            health_checked_at=dataset.health_checked_at,
            last_seen_healthy_at=dataset.last_seen_healthy_at,
            last_complete_scan_at=dataset.last_complete_scan_at,
            files=counts.files,
            folders=counts.folders,
            hidden_files=counts.hidden_files,
            growing_files=counts.growing_files,
            unreadable=counts.unreadable,
            missing_files=counts.missing_files,
            last_scan=None if item.last_run is None else ScanRunOut.of(item.last_run),
            question=None if item.question is None else question_out(item.question),
        )


class FailedJobOut(BaseModel):
    job_id: UUID
    error_code: str | None
    error_detail: str | None
    failed_at: datetime | None
    entry_id: UUID | None
    file_name: str | None


class WorkOut(BaseModel):
    """`kind` is the job kind, such as `sources.scan`. The screen names it."""

    kind: str
    waiting: int
    running: int
    paused: int
    failed: int
    failures: list[FailedJobOut]

    @classmethod
    def of(cls, work: WorkOfKind) -> Self:
        return cls(
            kind=work.kind,
            waiting=work.waiting,
            running=work.running,
            paused=work.paused,
            failed=work.failed,
            failures=[
                FailedJobOut(
                    job_id=job.job_id,
                    error_code=job.error_code,
                    error_detail=job.error_detail,
                    failed_at=job.failed_at,
                    entry_id=job.entry_id,
                    file_name=job.file_name,
                )
                for job in work.failures
            ],
        )


class SourceOut(BaseModel):
    id: UUID
    key: str
    display_name: str
    root_path: str
    origin: SourceOrigin
    health: Health
    health_detail: str | None
    health_checked_at: datetime | None
    last_complete_scan_at: datetime | None
    created_at: datetime
    removed_at: datetime | None
    files: int
    folders: int
    datasets: list[DatasetOut]
    # The scan that runs or is next, if any.
    scan: ScanJobOut | None
    # Counts only; the failures are at `/sources/{source_id}/work`.
    work: list[WorkOut]

    @classmethod
    def of(cls, item: SourceOverview) -> Self:
        source = item.source

        return cls(
            id=source.id,
            key=source.key,
            display_name=source.display_name,
            root_path=source.root_path,
            origin=source.origin,
            health=source.health,
            health_detail=source.health_detail,
            health_checked_at=source.health_checked_at,
            last_complete_scan_at=source.last_complete_scan_at,
            created_at=source.created_at,
            removed_at=source.removed_at,
            files=sum(dataset.counts.files for dataset in item.datasets),
            folders=sum(dataset.counts.folders for dataset in item.datasets),
            datasets=[DatasetOut.of(dataset) for dataset in item.datasets],
            scan=None if item.scan is None else ScanJobOut.of(item.scan),
            work=[WorkOut.of(work) for work in item.work],
        )


class SourceListOut(BaseModel):
    items: list[SourceOut]


class AvailableFolderOut(BaseModel):
    root_path: str
    display_name: str
    state: RootState
    year_folders: list[str]
    source_id: UUID | None
    was_removed: bool
    overlaps_with: list[str]

    @classmethod
    def of(cls, folder: AvailableFolder) -> Self:
        return cls(
            root_path=folder.root_path,
            display_name=folder.display_name,
            state=folder.state,
            year_folders=folder.year_folders,
            source_id=folder.source_id,
            was_removed=folder.was_removed,
            overlaps_with=folder.overlaps_with,
        )


class AvailableFoldersOut(BaseModel):
    items: list[AvailableFolderOut]


class SourceAdd(BaseModel):
    root_path: Annotated[str, Field(max_length=4096)]
    display_name: SourceName | None = None


class SourceEdit(BaseModel):
    display_name: SourceName


class RetryAsk(BaseModel):
    """One job, all failed work of one kind, or all failed work of the source."""

    job_id: UUID | None = None
    kind: str | None = None


class RetryOut(BaseModel):
    queued: int
