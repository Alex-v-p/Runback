"""What other features may ask about files: reading them, and whether they are there.

`announce_content_ready` works the other way round: it tells the other features about a file.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.core.config import get_settings
from runback.sources.contracts import (
    ContentHandle,
    ContentUnavailable,
    FileErrorCode,
    FileFacts,
    FileSource,
    FileSourceError,
    UnavailableReason,
)
from runback.sources.entries import real_path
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


Availability = Literal[
    "available",
    "growing",
    "missing",
    "offline",
    "no_access",
    "unreadable",
    "needs_check",
    "not_checked",
]


def availability(entry: Entry, source: Source, dataset: Dataset) -> Availability:
    """What a list may say about a file without opening it. "Hidden" is separate: `entry.hidden_at`.

    `needs_check`: the folder looks different from before, and the owner has not said yet what is true.
    """
    # The order of rule 23: a place that is away says so, also about a file that was gone already.
    healths = (source.health, dataset.health)

    if "denied" in healths or entry.access in ("denied", "excluded"):
        return "no_access"

    if "offline" in healths:
        return "offline"

    # An empty mount or a year in doubt is uncertain, and uncertain never reads as gone.
    if "unverified" in healths:
        return "needs_check"

    if entry.presence == "missing":
        return "missing"

    if entry.stability == "growing":
        return "growing"

    if entry.access == "unreadable":
        return "unreadable"

    return "available" if entry.kind == "directory" or entry.content_id is not None else "not_checked"


@dataclass(frozen=True)
class UnreadableFile:
    entry: Entry
    availability: Availability


def unreadable_files(db: Session) -> list[UnreadableFile]:
    """The files and folders of reachable datasets that could not be read, for the check-up list."""
    rows = db.execute(
        select(Entry, Source, Dataset)
        .join(Source, Source.id == Entry.source_id)
        .join(Dataset, Dataset.id == Entry.dataset_id)
        .where(
            Entry.access != "ok",
            Entry.presence == "present",
            Entry.hidden_at.is_(None),
            Source.removed_at.is_(None),
        )
        .order_by(Entry.sort_key, Entry.id)
    ).all()
    files = [UnreadableFile(entry, availability(entry, source, dataset)) for entry, source, dataset in rows]

    return [file for file in files if file.availability in ("no_access", "unreadable")]


def file_source(source: Source) -> FileSource:
    return LocalFileSource(get_settings().sources_root, source.root_path)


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
        relative_path = real_path(entry)

        try:
            facts = files.stat(relative_path)
            # A permission that was taken away since the scan does not show in the facts.
            files.open(relative_path).close()
        except FileSourceError as error:
            reasons.add(REASON_BY_FILE_ERROR[error.code])
            continue

        if facts.size_bytes != expected_size or was_replaced(facts, entry.size_bytes, entry.modified_at):
            reasons.add("changed")
            continue

        return ContentHandle(files, entry, relative_path, facts)

    raise ContentUnavailable(min(reasons, key=REASONS_BY_USEFULNESS.index))


def announce_content_ready(db: Session, content: Content, entry: Entry) -> None:
    """Lets every feature queue its follow-up work, in the caller's transaction.

    Called for a finished file that is new, was replaced, moved or came back. A file that is still
    being written, or that cannot be read, is not announced.
    """
    # Imported here: features.py imports this package.
    from runback.features import CONTENT_LISTENERS

    for listener in CONTENT_LISTENERS:
        listener(db, content, entry)


def was_replaced(facts: FileFacts, size_bytes: int | None, modified_at: datetime | None) -> bool:
    """Whether the file changed since the last scan: it may show other footage under this name.

    `FileFacts` and PostgreSQL both keep microseconds, so an untouched file compares equal.
    """
    return facts.kind != "file" or facts.size_bytes != size_bytes or facts.modified_at != modified_at


def _known_problem(entry: Entry, source: Source, dataset: Dataset) -> UnavailableReason | None:
    for health in (source.health, dataset.health):
        if health == "offline":
            return "offline"

        if health == "denied":
            return "denied"

    if entry.presence == "missing":
        return "missing"

    if entry.access in ("denied", "excluded") or entry.left_out_at or dataset.left_out_at:
        return "denied"

    if entry.stability == "growing":
        return "changed"

    return "unreadable" if entry.access == "unreadable" else None
