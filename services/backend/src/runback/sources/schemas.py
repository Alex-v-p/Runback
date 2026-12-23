"""What the sources API sends and accepts. No field holds an address or path outside the app."""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from runback.core.enums import MediaKind, ReviewState
from runback.jobs.models import Job, JobState
from runback.sources.contracts import RootState
from runback.sources.matches import FolderMatch
from runback.sources.models import (
    Content,
    ContentMatch,
    Entry,
    Health,
    MatchReason,
    ScanError,
    ScanRun,
    ScanState,
    SourceOrigin,
)
from runback.sources.overview import DatasetOverview, SourceOverview
from runback.sources.registration import AvailableFolder
from runback.sources.scan import unread_paths
from runback.sources.versions import ChangedFile, FileVersion
from runback.sources.work import WorkOfKind

MAX_BULK_ITEMS = 500

SourceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
BulkIds = Annotated[list[UUID], Field(min_length=1, max_length=MAX_BULK_ITEMS)]


class ScanJobOut(BaseModel):
    id: UUID
    state: JobState
    files_seen: int | None
    started_at: datetime | None

    @classmethod
    def of(cls, job: Job) -> Self:
        files = None if job.progress_done is None else int(job.progress_done)

        return cls(id=job.id, state=job.state, files_seen=files, started_at=job.started_at)


class ScanQuestionOut(BaseModel):
    """The scan found something that looks wrong and changed nothing. The owner can confirm it."""

    scan_run_id: UUID
    reason: Literal["empty", "most_files_gone"]
    gone: int
    known_files: int
    examples: list[str]
    is_other_disk: bool
    # Paths that could not be read. While there are any, the question cannot be confirmed.
    unread: list[str]
    asked_at: datetime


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
            question=None if item.question is None else _question(item.question),
        )


def _question(run: ScanRun) -> ScanQuestionOut:
    detail = run.detail or {}

    return ScanQuestionOut(
        scan_run_id=run.id,
        reason=detail["reason"],
        gone=len(detail["lost"]),
        known_files=detail["known_files"],
        examples=detail["examples"],
        is_other_disk=detail["is_other_disk"],
        unread=unread_paths(run),
        asked_at=run.started_at,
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


class ScanAsk(BaseModel):
    """What to scan: one source, one dataset, the dataset around a file or folder, or everything."""

    source_id: UUID | None = None
    dataset_id: UUID | None = None
    entry_id: UUID | None = None


class RetryAsk(BaseModel):
    """One job, all failed work of one kind, or all failed work of the source."""

    job_id: UUID | None = None
    kind: str | None = None


class RetryOut(BaseModel):
    queued: int


class HideAsk(BaseModel):
    entry_ids: BulkIds
    hidden: bool


class HiddenFileOut(BaseModel):
    entry_id: UUID
    hidden_at: datetime | None


class HideOut(BaseModel):
    items: list[HiddenFileOut]


class OwnerDataOut(BaseModel):
    bookmarks: int
    notes: int
    has_position: bool
    corrections: int


class FileVersionOut(BaseModel):
    content_id: UUID
    media_kind: MediaKind
    size_bytes: int
    seen_from: datetime
    seen_until: datetime | None
    is_current: bool
    owner_data: OwnerDataOut

    @classmethod
    def of(cls, version: FileVersion) -> Self:
        content: Content = version.content
        data = version.owner_data

        return cls(
            content_id=content.id,
            media_kind=content.media_kind,
            size_bytes=content.size_bytes,
            seen_from=version.seen_from,
            seen_until=version.seen_until,
            is_current=version.seen_until is None,
            owner_data=OwnerDataOut(
                bookmarks=data.bookmarks,
                notes=data.notes,
                has_position=data.has_position,
                corrections=data.corrections,
            ),
        )


class FileVersionsOut(BaseModel):
    """Newest first."""

    items: list[FileVersionOut]


class ChangedFileOut(BaseModel):
    entry_id: UUID
    name: str
    relative_path: str
    source_id: UUID
    versions: list[FileVersionOut]

    @classmethod
    def of(cls, file: ChangedFile) -> Self:
        return cls(
            entry_id=file.entry.id,
            name=file.entry.name,
            relative_path=file.entry.relative_path,
            source_id=file.entry.source_id,
            versions=[FileVersionOut.of(version) for version in file.versions],
        )


class ChangedFilesOut(BaseModel):
    items: list[ChangedFileOut]


class CarryOverAsk(BaseModel):
    from_content_id: UUID


class MatchFileOut(BaseModel):
    entry_id: UUID
    source_id: UUID
    name: str
    relative_path: str
    size_bytes: int | None
    modified_at: datetime | None

    @classmethod
    def of(cls, entry: Entry) -> Self:
        return cls(
            entry_id=entry.id,
            source_id=entry.source_id,
            name=entry.name,
            relative_path=entry.relative_path,
            size_bytes=entry.size_bytes,
            modified_at=entry.modified_at,
        )


class MatchOut(BaseModel):
    """For a possible move, `file` is the one that is gone and `other_file` the one that turned up."""

    id: UUID
    reason: MatchReason
    state: ReviewState
    # Whether the bytes were compared completely, or only samples of them.
    compared_in_full: bool
    created_at: datetime
    decided_at: datetime | None
    file: MatchFileOut | None
    other_file: MatchFileOut | None

    @classmethod
    def of(cls, match: ContentMatch, file: Entry | None, other_file: Entry | None) -> Self:
        return cls(
            id=match.id,
            reason=match.reason,
            state=match.state,
            compared_in_full=match.content_id == match.other_content_id
            or "full_comparison" in (match.evidence or {}),
            created_at=match.created_at,
            decided_at=match.decided_at,
            file=None if file is None else MatchFileOut.of(file),
            other_file=None if other_file is None else MatchFileOut.of(other_file),
        )


class FolderMatchOut(BaseModel):
    folder_id: UUID | None
    folder_path: str
    other_folder_id: UUID | None
    other_folder_path: str
    files: int
    match_ids: list[UUID]

    @classmethod
    def of(cls, match: FolderMatch) -> Self:
        return cls(
            folder_id=match.folder_id,
            folder_path=match.folder_path,
            other_folder_id=match.other_folder_id,
            other_folder_path=match.other_folder_path,
            files=len(match.match_ids),
            match_ids=match.match_ids,
        )


class FolderMatchesOut(BaseModel):
    items: list[FolderMatchOut]


class DecisionAsk(BaseModel):
    """`suggested` undoes an earlier decision."""

    match_ids: BulkIds
    decision: ReviewState


class FolderDecisionAsk(BaseModel):
    """All suggested moves between two folders, named by the paths that `/sources/matches/folders` gave.

    One decision however many files it covers, so the limit on bulk actions does not apply.
    """

    folder_id: UUID
    other_folder_id: UUID
    decision: Literal["accepted", "rejected"]


class DecisionOut(BaseModel):
    decided: int
