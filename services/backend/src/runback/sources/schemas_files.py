"""What the sources API sends and accepts about hidden and replaced files, and pairs that may be the same."""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field

from runback.core.enums import MediaKind, ReviewState
from runback.sources.matches import FolderMatch
from runback.sources.models import (
    Content,
    ContentMatch,
    Entry,
    MatchReason,
)
from runback.sources.versions import ChangedFile, FileVersion

MAX_BULK_ITEMS = 500


BulkIds = Annotated[list[UUID], Field(min_length=1, max_length=MAX_BULK_ITEMS)]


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
