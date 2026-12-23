"""Files whose bytes were replaced: which owner data sits on the earlier version, and moving it over.

Runback never moves it by itself: a bookmark at 10:00 may show something else in the new file.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from runback.activity.models import ActivityEvent
from runback.activity.service import OWNER, record
from runback.core.errors import Conflict, NotFound
from runback.games.models import Rendition
from runback.sources import owner_data
from runback.sources.models import Content, Entry, EntryContent, Source
from runback.sources.owner_data import OwnerData

CARRIED_OVER = "file.owner_data_carried_over"
CARRY_OVER_UNDONE = "file.owner_data_carry_over_undone"


@dataclass(frozen=True)
class FileVersion:
    content: Content
    seen_from: datetime
    # None for the version that is there now.
    seen_until: datetime | None
    owner_data: OwnerData


@dataclass(frozen=True)
class ChangedFile:
    """A file that holds other bytes than those the owner worked on."""

    entry: Entry
    versions: list[FileVersion]


def versions_of(db: Session, entry_id: UUID) -> list[FileVersion]:
    """Newest first."""
    rows = db.execute(
        select(EntryContent, Content)
        .join(Content, Content.id == EntryContent.content_id)
        .where(EntryContent.entry_id == entry_id)
        .order_by(EntryContent.valid_from.desc(), EntryContent.id.desc())
    ).all()

    return [
        FileVersion(content, interval.valid_from, interval.valid_to, owner_data.on_content(db, content.id))
        for interval, content in rows
    ]


def changed_files(db: Session) -> list[ChangedFile]:
    """The present files with owner data on an earlier version, for the owner to look at."""
    earlier = aliased(EntryContent)
    entries = db.scalars(
        select(Entry)
        .join(Source, Source.id == Entry.source_id)
        .where(
            Entry.presence == "present",
            Entry.hidden_at.is_(None),
            Source.removed_at.is_(None),
            Entry.id.in_(
                select(earlier.entry_id)
                .where(earlier.valid_to.is_not(None))
                .group_by(earlier.entry_id)
                .having(func.count() > 0)
            ),
        )
        .order_by(Entry.sort_key, Entry.id)
    ).all()
    files = [ChangedFile(entry, versions_of(db, entry.id)) for entry in entries]

    return [file for file in files if any(_is_left_behind(version) for version in file.versions)]


def _is_left_behind(version: FileVersion) -> bool:
    return version.seen_until is not None and bool(version.owner_data)


def carry_over(
    db: Session,
    entry_id: UUID,
    from_content_id: UUID,
    announce: Callable[[Session, Content, Entry], None],
) -> list[FileVersion]:
    entry = _file(db, entry_id)
    earlier_ids = {version.content.id for version in versions_of(db, entry_id) if version.seen_until}

    if from_content_id not in earlier_ids:
        raise NotFound("This file has no such earlier version.", code="version_not_found")

    if entry.content_id is None or entry.stability != "stable":
        raise Conflict("The new file is not finished yet. Try again later.", code="file_not_ready")

    copy = db.scalar(
        select(func.count())
        .select_from(Entry)
        .where(Entry.content_id == from_content_id, Entry.presence == "present")
    )

    if copy:
        raise Conflict(
            "Another file still holds the earlier version, so your marks stay with that one.",
            code="earlier_version_in_use",
        )

    if _has_recording(db, from_content_id) and not _has_recording(db, entry.content_id):
        raise Conflict("Runback is still looking at the new file. Try again later.", code="file_not_ready")

    moved = owner_data.move_between_contents(db, from_content_id, entry.content_id)
    record(
        db,
        actor=OWNER,
        action=CARRIED_OVER,
        target_type="entry",
        target_id=entry.id,
        target_label=entry.name,
        summary=f"Moved your marks and notes to the new version of {entry.name}",
        changes=moved,
        source="sources",
    )
    announce(db, db.get_one(Content, entry.content_id), entry)

    return versions_of(db, entry_id)


def undo_carry_over(
    db: Session, entry_id: UUID, announce: Callable[[Session, Content, Entry], None]
) -> list[FileVersion]:
    """Takes back the last carry-over of this file that was not undone yet."""
    entry = _file(db, entry_id)
    undone = aliased(ActivityEvent)
    event = db.scalars(
        select(ActivityEvent)
        .where(
            ActivityEvent.target_type == "entry",
            ActivityEvent.target_id == str(entry_id),
            ActivityEvent.action == CARRIED_OVER,
            ~select(undone.id)
            .where(undone.corrects_event_id == ActivityEvent.id, undone.action == CARRY_OVER_UNDONE)
            .exists(),
        )
        .order_by(ActivityEvent.occurred_at.desc(), ActivityEvent.id.desc())
        .limit(1)
    ).one_or_none()

    if event is None:
        raise Conflict("There is nothing to undo for this file.", code="nothing_to_undo")

    changes: dict[str, Any] = event.changes or {}

    if entry.content_id is None or str(entry.content_id) != changes["new_content_id"]:
        raise Conflict("This file changed again since, so this cannot be undone.", code="cannot_undo")

    owner_data.undo_move_between_contents(db, changes)
    record(
        db,
        actor=OWNER,
        action=CARRY_OVER_UNDONE,
        target_type="entry",
        target_id=entry.id,
        target_label=entry.name,
        summary=f"Moved your marks and notes back to the earlier version of {entry.name}",
        source="sources",
        corrects_event_id=event.id,
    )
    announce(db, db.get_one(Content, entry.content_id), entry)

    return versions_of(db, entry_id)


def _file(db: Session, entry_id: UUID) -> Entry:
    entry = db.scalars(
        select(Entry).where(Entry.id == entry_id, Entry.kind == "file").with_for_update()
    ).one_or_none()

    if entry is None:
        raise NotFound("This file does not exist.", code="file_not_found")

    return entry


def _has_recording(db: Session, content_id: UUID) -> bool:
    return (
        db.scalar(select(func.count()).select_from(Rendition).where(Rendition.content_id == content_id)) != 0
    )
