"""Files whose bytes were replaced: which owner data sits on the earlier version, and moving it over.

Runback never moves it by itself: a bookmark at 10:00 may show something else in the new file.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Select, func, select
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
    """Newest first. Bytes that came back are listed once, at the last time they were there."""
    current_id = db.scalar(select(Entry.content_id).where(Entry.id == entry_id))
    rows = db.execute(
        select(EntryContent, Content)
        .join(Content, Content.id == EntryContent.content_id)
        .where(EntryContent.entry_id == entry_id)
        .order_by(EntryContent.valid_from.desc(), EntryContent.id.desc())
    ).all()

    versions: dict[UUID, FileVersion] = {}

    for interval, content in rows:
        if content.id in versions:
            continue

        data = (
            owner_data.on_content(db, content.id)
            if content.id == current_id
            else owner_data.left_on(db, content.id, current_id)
        )
        versions[content.id] = FileVersion(content, interval.valid_from, interval.valid_to, data)

    return list(versions.values())


def changed_files(db: Session) -> list[ChangedFile]:
    """The present files with owner data on an earlier version, for the owner to look at."""
    earlier = aliased(EntryContent)
    entries = db.scalars(
        select(Entry)
        .join(Source, Source.id == Entry.source_id)
        .where(
            Entry.presence == "present",
            Entry.hidden_at.is_(None),
            # While a file is still being written or cannot be read, nobody knows whether it changed.
            Entry.content_id.is_not(None),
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

    return [
        file for file in files if any(_is_left_behind(db, file.entry, version) for version in file.versions)
    ]


def _is_left_behind(db: Session, entry: Entry, version: FileVersion) -> bool:
    """Not when a file still holds that version: this one, after it was put back, or a copy."""
    data = version.owner_data

    if version.seen_until is None or not data:
        return False

    if owner_data.is_held_by_a_file(db, [version.content.id]):
        return False

    can_still_move = replace(data, bookmarks=data.bookmarks - data.bookmarks_that_stay)

    # Bookmarks that stay would keep the file listed for good, so carrying over once settles them.
    return bool(can_still_move) or not _was_carried_over(db, entry, version.content.id)


def _was_carried_over(db: Session, entry: Entry, from_content_id: UUID) -> bool:
    """To the version that is there now, and not undone."""
    carry_over_id = db.scalar(
        _standing_carry_overs(entry.id)
        .with_only_columns(ActivityEvent.id)
        .where(
            ActivityEvent.changes["old_content_id"].astext == str(from_content_id),
            ActivityEvent.changes["new_content_id"].astext == str(entry.content_id),
        )
        .limit(1)
    )

    return carry_over_id is not None


def _standing_carry_overs(entry_id: UUID) -> Select[ActivityEvent]:
    """Those that were not undone."""
    undone = aliased(ActivityEvent)

    return select(ActivityEvent).where(
        ActivityEvent.target_type == "entry",
        ActivityEvent.target_id == str(entry_id),
        ActivityEvent.action == CARRIED_OVER,
        ~select(undone.id)
        .where(undone.corrects_event_id == ActivityEvent.id, undone.action == CARRY_OVER_UNDONE)
        .exists(),
    )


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

    if owner_data.is_held_by_a_file(db, [from_content_id]):
        raise Conflict(
            "Another file still holds the earlier version, so your marks stay with that one.",
            code="earlier_version_in_use",
        )

    if _has_recording(db, from_content_id) and not _has_recording(db, entry.content_id):
        raise Conflict("Runback is still looking at the new file. Try again later.", code="file_not_ready")

    # Taking those of a recording that another file still shows would take them from that file.
    is_shared = owner_data.is_shown_by_a_file(db, from_content_id)
    stayed = owner_data.count_on_other_recording(db, from_content_id, entry.content_id) if is_shared else 0
    pages_that_stayed = owner_data.count_pages_that_stay(db, from_content_id, entry.content_id)
    moved = owner_data.move_between_contents(
        db, from_content_id, entry.content_id, with_recording=not is_shared
    )
    summary = (
        f"Moved your marks and notes to the new version of {entry.name}"
        if any(moved["moved"].values())
        else f"Left your marks and notes with the earlier version of {entry.name}"
    )

    if stayed:
        summary += ". Notes and corrections for the whole recording stayed with the other files that show it"

    if pages_that_stayed:
        summary += ". Bookmarks on pages that you marked again stayed with the earlier version"

    record(
        db,
        actor=OWNER,
        action=CARRIED_OVER,
        # "Leave them with the earlier version" is a no.
        outcome="succeeded" if any(moved["moved"].values()) else "rejected",
        target_type="entry",
        target_id=entry.id,
        target_label=entry.name,
        summary=summary,
        changes={**moved, "stayed_on_recording": stayed, "pages_that_stayed": pages_that_stayed},
        source="sources",
    )
    announce(db, db.get_one(Content, entry.content_id), entry)

    return versions_of(db, entry_id)


def undo_carry_over(
    db: Session, entry_id: UUID, announce: Callable[[Session, Content, Entry], None]
) -> list[FileVersion]:
    """Takes back the last carry-over of this file that was not undone yet."""
    entry = _file(db, entry_id)
    event = db.scalars(
        _standing_carry_overs(entry_id)
        .order_by(ActivityEvent.occurred_at.desc(), ActivityEvent.id.desc())
        .limit(1)
    ).one_or_none()

    if event is None:
        raise Conflict("There is nothing to undo for this file.", code="nothing_to_undo")

    changes: dict[str, Any] = event.changes or {}

    if entry.content_id is None or str(entry.content_id) != changes["new_content_id"]:
        raise Conflict("This file changed again since, so this cannot be undone.", code="cannot_undo")

    kept = owner_data.undo_move_between_contents(db, changes)
    summary = (
        f"Moved your marks and notes back to the earlier version of {entry.name}"
        if any(changes["moved"].values())
        else f"Took back that you left your marks and notes with the earlier version of {entry.name}"
    )

    if kept:
        summary += f". What you changed since stayed with the new version: {', '.join(kept)}"

    record(
        db,
        actor=OWNER,
        action=CARRY_OVER_UNDONE,
        target_type="entry",
        target_id=entry.id,
        target_label=entry.name,
        summary=summary,
        changes={"kept_on_new_version": kept},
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
