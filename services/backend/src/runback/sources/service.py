"""Reading recordings by content, and telling other features about new files."""

import os
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.core.config import get_settings
from runback.core.paths import resolve_inside
from runback.sources.contracts import (
    ContentHandle,
    ContentUnavailable,
    FileErrorCode,
    FileFacts,
    FileSource,
    FileSourceError,
    UnavailableReason,
)
from runback.sources.local import LocalFileSource
from runback.sources.models import Content, Dataset, Entry, Source

# When no copy can be read: the reason that says most about getting the file back comes first.
REASONS_BY_USEFULNESS: tuple[UnavailableReason, ...] = (
    "offline",
    "denied",
    "unreadable",
    "changed",
    "missing",
    "unknown",
)

REASON_BY_FILE_ERROR: dict[FileErrorCode, UnavailableReason] = {
    "missing": "missing",
    "denied": "denied",
    "unreadable": "unreadable",
    "unsafe": "denied",
}


def file_source(source: Source) -> FileSource:
    return LocalFileSource(resolve_inside(get_settings().sources_root, source.root_path))


def open_content(db: Session, content_id: UUID) -> ContentHandle:
    """An available location of the content; exact duplicates stand in for each other."""
    locations = db.execute(
        select(Entry, Source, Dataset)
        .join(Source, Source.id == Entry.source_id)
        .join(Dataset, Dataset.id == Entry.dataset_id)
        .where(Entry.content_id == content_id, Source.enabled, Source.removed_at.is_(None))
        .order_by(Entry.id)
    ).all()
    expected_size = db.scalar(select(Content.size_bytes).where(Content.id == content_id))
    reasons: set[UnavailableReason] = {"unknown"}

    for entry, source, dataset in locations:
        reason = _known_problem(entry, source, dataset)

        if reason is not None:
            reasons.add(reason)
            continue

        files = file_source(source)
        relative_path = entry_path(entry)

        try:
            facts = files.stat(relative_path)
        except FileSourceError as error:
            reasons.add(REASON_BY_FILE_ERROR[error.code])
            continue

        if facts.size_bytes != expected_size or _was_replaced(entry, facts):
            reasons.add("changed")
            continue

        return ContentHandle(files, entry, relative_path, facts)

    raise ContentUnavailable(min(reasons, key=REASONS_BY_USEFULNESS.index))


def entry_path(entry: Entry) -> str:
    """The path that opens the file, also when `relative_path` is an escaped form of it."""
    return entry.relative_path if entry.path_bytes is None else os.fsdecode(entry.path_bytes)


def announce_content_ready(db: Session, content: Content, entry: Entry) -> None:
    """Lets every feature queue its follow-up work, in the caller's transaction.

    Nothing calls this yet: the scanner does, once a file is stable and has a content identity.
    """
    # Imported here: features.py imports this package.
    from runback.features import CONTENT_LISTENERS

    for listener in CONTENT_LISTENERS:
        listener(db, content, entry)


def _was_replaced(entry: Entry, facts: FileFacts) -> bool:
    """Whether the file changed since the last scan: it may show other footage under this name.

    `FileFacts` and PostgreSQL both keep microseconds, so an untouched file compares equal.
    """
    return (
        facts.kind != "file" or facts.size_bytes != entry.size_bytes or facts.modified_at != entry.modified_at
    )


def _known_problem(entry: Entry, source: Source, dataset: Dataset) -> UnavailableReason | None:
    for health in (source.health, dataset.health):
        if health == "offline":
            return "offline"

        if health == "denied":
            return "denied"

    if entry.presence == "missing":
        return "missing"

    if entry.access in ("denied", "excluded"):
        return "denied"

    return "unreadable" if entry.access == "unreadable" else None
