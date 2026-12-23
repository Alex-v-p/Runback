"""What belongs to bytes that were replaced at a path, and moving it to the new ones on request.

Nothing ever moves by itself: the new file may show something else at the same second or page.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from runback.core.db import Json
from runback.core.errors import Conflict, NotFound
from runback.documents.models import DocumentInfo
from runback.games.models import Recording, Rendition
from runback.library.history import record_change
from runback.library.inputs import BULK_LIMIT, PageNumber
from runback.library.locations import find_entries_of_contents
from runback.library.models import Bookmark, Note, PlaybackPosition
from runback.library.timeline import load_lengths
from runback.media.models import MediaProbe
from runback.moments import service as moments_service
from runback.moments.models import Moment
from runback.sources.models import Content, Entry, EntryContent

LeftBehindReason = Literal["beyond_the_end", "page_missing", "already_there", "not_a_video"]


class EarlierVersion(BaseModel):
    content_id: UUID
    replaced_at: datetime | None
    bookmarks: int
    notes: int
    has_position: bool
    in_another_place: bool = Field(
        description="The earlier version is still in the library elsewhere, so its data stays there."
    )


class CarryOverInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_content_id: UUID
    pages: dict[UUID, PageNumber] = Field(
        default_factory=dict,
        max_length=BULK_LIMIT,
        description="Another page for a bookmark whose page is not in the new version, by bookmark.",
    )


class LeftBehind(BaseModel):
    """Stays with the earlier version, with its name and note."""

    kind: Literal["bookmark", "position"]
    bookmark_id: UUID | None = None
    title: str | None = None
    position_ms: int | None = None
    page_number: int | None = None
    reason: LeftBehindReason


class CarryOver(BaseModel):
    bookmarks: int
    notes: int
    position: bool
    left_behind: list[LeftBehind]
    event_id: UUID | None = Field(description="Give it to undo; null when nothing was carried over.")


@dataclass(frozen=True)
class OwnerData:
    """Everything the owner made on one content. `moments` are the bookmarked ones."""

    moments: Sequence[tuple[Bookmark, Moment]]
    files: Sequence[Bookmark]
    notes: Sequence[Note]
    position: PlaybackPosition | None

    @property
    def is_empty(self) -> bool:
        return not (self.moments or self.files or self.notes or self.position)


# ---------------------------------------------------------------- reading


def find_earlier_versions(db: Session, entry_id: UUID, content_id: UUID | None) -> list[EarlierVersion]:
    """The replaced versions of a file that still hold something of the owner, newest first."""
    history = db.execute(
        select(EntryContent.content_id, func.max(EntryContent.valid_to).label("replaced_at"))
        .where(EntryContent.entry_id == entry_id, EntryContent.valid_to.is_not(None))
        .group_by(EntryContent.content_id)
        .order_by(func.max(EntryContent.valid_to).desc())
    ).all()
    earlier = [row for row in history if row.content_id != content_id]
    places = find_entries_of_contents(db, [row.content_id for row in earlier])
    versions = []

    for row in earlier:
        data = _owner_data(db, entry_id, row.content_id)

        if data.is_empty:
            continue

        versions.append(
            EarlierVersion(
                content_id=row.content_id,
                replaced_at=row.replaced_at,
                bookmarks=len(data.moments) + len(data.files),
                notes=len(data.notes),
                has_position=data.position is not None,
                in_another_place=any(place.present for place in places[row.content_id]),
            )
        )

    return versions


def _owner_data(db: Session, entry_id: UUID, content_id: UUID) -> OwnerData:
    live = Bookmark.deleted_at.is_(None)
    moments = db.execute(
        select(Bookmark, Moment)
        .join(Moment, Moment.id == Bookmark.moment_id)
        .where(live, Moment.content_id == content_id)
        .order_by(Moment.start_ms, Bookmark.id)
    )
    files = db.scalars(
        select(Bookmark)
        .where(live, Bookmark.entry_id == entry_id, Bookmark.content_id == content_id)
        .order_by(Bookmark.page_number, Bookmark.id)
    )
    # A note on another entry with the same bytes belongs to that entry.
    notes = db.scalars(
        select(Note).where(
            Note.deleted_at.is_(None),
            Note.content_id == content_id,
            Note.entry_id.is_(None) | (Note.entry_id == entry_id),
        )
    )

    return OwnerData(
        moments=[(bookmark, moment) for bookmark, moment in moments],
        files=files.all(),
        notes=notes.all(),
        position=db.get(PlaybackPosition, content_id),
    )


# ---------------------------------------------------------------- carrying over


def carry_over(db: Session, entry_id: UUID, given: CarryOverInput) -> CarryOver:
    entry = db.scalar(select(Entry).where(Entry.id == entry_id).with_for_update())

    if entry is None or entry.content_id is None:
        raise NotFound("This file is not in the library.")

    was_here = db.scalar(
        select(EntryContent.id).where(
            EntryContent.entry_id == entry_id, EntryContent.content_id == given.from_content_id
        )
    )

    if was_here is None or given.from_content_id == entry.content_id:
        raise NotFound("This file has no such earlier version.")

    places = find_entries_of_contents(db, [given.from_content_id])[given.from_content_id]

    if any(place.present for place in places):
        raise Conflict(
            "The earlier version is still in the library elsewhere. Its bookmarks and notes stay there.",
            code="version_still_present",
        )

    return _move_owner_data(db, entry, given.from_content_id, entry.content_id, given.pages)


def undo_carry_over(db: Session, entry_id: UUID, changes: Json, *, event_id: UUID) -> UUID:
    """Moves exactly what was carried over back, when all of it is still where it was put.

    `changes` is what the event of the carry-over recorded.
    """
    old_id, new_id = (UUID(value) for value in changes["content_id"])
    old_pages: dict[str, int | None] = changes["pages"]
    moments = db.scalars(
        select(Moment).where(
            Moment.id.in_(changes["moment_ids"]), Moment.content_id == new_id, Moment.deleted_at.is_(None)
        )
    ).all()
    bookmarks = db.scalars(
        select(Bookmark).where(
            Bookmark.id.in_(old_pages), Bookmark.content_id == new_id, Bookmark.deleted_at.is_(None)
        )
    ).all()
    notes = db.scalars(
        select(Note).where(
            Note.id.in_(changes["note_ids"]), Note.content_id == new_id, Note.deleted_at.is_(None)
        )
    ).all()
    is_complete = (
        len(moments) == len(changes["moment_ids"])
        and len(bookmarks) == len(old_pages)
        and len(notes) == len(changes["note_ids"])
    )

    if not is_complete:
        raise Conflict("Some of it has changed since, so this cannot be undone.", code="changed_since")

    recording_id = _recording_of(db, old_id)

    for moment in moments:
        moments_service.move_moment(
            moment, recording_id=recording_id or moment.recording_id, content_id=old_id
        )

    for bookmark in bookmarks:
        bookmark.content_id = old_id
        bookmark.page_number = old_pages[str(bookmark.id)]

    for note in notes:
        note.content_id = old_id
        note.recording_id = recording_id if note.recording_id else None

    # The position is left alone: the owner may have watched the new version since.
    db.flush()
    entry = db.get_one(Entry, entry_id)
    event = record_change(
        db,
        "file.carry_over_undone",
        target_type="entry",
        target_id=entry_id,
        target_label=entry.name,
        summary=f"Moved bookmarks and notes on {entry.name} to its new version",
        corrects_event_id=event_id,
    )

    return event.id


def _move_owner_data(
    db: Session, entry: Entry, old_id: UUID, new_id: UUID, pages: dict[UUID, int]
) -> CarryOver:
    data = _owner_data(db, entry.id, old_id)
    present = _owner_data(db, entry.id, new_id)
    recording_id = _recording_of(db, new_id)
    moved_moments, stayed = _move_seconds(db, data, present, new_id, recording_id)
    moved_files, stayed_files = _move_files(db, data, present, new_id, pages)
    position_moved, stayed_position = _move_position(db, data, present, new_id)

    for note in data.notes:
        note.content_id = new_id
        note.recording_id = recording_id if note.recording_id else None

    db.flush()
    event_id = None

    if moved_moments or moved_files or data.notes or position_moved:
        event = record_change(
            db,
            "file.carried_over",
            target_type="entry",
            target_id=entry.id,
            target_label=entry.name,
            summary=f"Moved bookmarks and notes on {entry.name} to its new version",
            changes={
                "content_id": (old_id, new_id),
                "moment_ids": moved_moments,
                "pages": {str(bookmark.id): old_page for bookmark, old_page in moved_files},
                "note_ids": [note.id for note in data.notes],
                "position_moved": position_moved,
            },
        )
        event_id = event.id

    return CarryOver(
        bookmarks=len(moved_moments) + len(moved_files),
        notes=len(data.notes),
        position=position_moved,
        left_behind=[*stayed, *stayed_files, *stayed_position],
        event_id=event_id,
    )


def _move_seconds(
    db: Session, data: OwnerData, present: OwnerData, new_id: UUID, recording_id: UUID | None
) -> tuple[list[UUID], list[LeftBehind]]:
    if not data.moments:
        return [], []

    is_video = db.get_one(Content, new_id).media_kind == "video"
    probe = db.get(MediaProbe, new_id)

    if is_video and (recording_id is None or probe is None or probe.state == "pending"):
        raise _still_being_read()

    duration_ms = probe.duration_ms if probe else None
    taken = {moment.start_ms for _, moment in present.moments}
    moved: list[UUID] = []
    stayed: list[LeftBehind] = []

    for bookmark, moment in data.moments:
        reason: LeftBehindReason | None = None

        if recording_id is None:
            reason = "not_a_video"
        elif duration_ms is not None and moment.start_ms > duration_ms:
            reason = "beyond_the_end"
        elif moment.start_ms in taken:
            reason = "already_there"
        else:
            moments_service.move_moment(moment, recording_id=recording_id, content_id=new_id)
            moved.append(moment.id)

        if reason is not None:
            stayed.append(
                LeftBehind(
                    kind="bookmark",
                    bookmark_id=bookmark.id,
                    title=moment.title,
                    position_ms=moment.start_ms,
                    reason=reason,
                )
            )

    return moved, stayed


def _move_files(
    db: Session, data: OwnerData, present: OwnerData, new_id: UUID, pages: dict[UUID, int]
) -> tuple[list[tuple[Bookmark, int | None]], list[LeftBehind]]:
    """The moved bookmarks with the page they had before."""
    has_pages = any(bookmark.page_number for bookmark in data.files)
    document = db.get(DocumentInfo, new_id)

    if has_pages and document is None and db.get_one(Content, new_id).media_kind == "pdf":
        raise _still_being_read()

    page_count = (document.page_count if document else 0) if has_pages else None
    taken = {bookmark.page_number for bookmark in present.files}
    moved: list[tuple[Bookmark, int | None]] = []
    stayed: list[LeftBehind] = []

    for bookmark in data.files:
        old_page = bookmark.page_number
        new_page = pages.get(bookmark.id, old_page) if old_page is not None else None
        reason: LeftBehindReason | None = None

        if new_page is not None and page_count is not None and new_page > page_count:
            reason = "page_missing"
        elif new_page is not None and new_page in taken:
            reason = "already_there"
        else:
            bookmark.content_id = new_id
            bookmark.page_number = new_page
            taken.add(new_page)
            moved.append((bookmark, old_page))

        if reason is not None:
            stayed.append(
                LeftBehind(
                    kind="bookmark",
                    bookmark_id=bookmark.id,
                    title=bookmark.title,
                    page_number=old_page,
                    reason=reason,
                )
            )

    return moved, stayed


def _move_position(
    db: Session, data: OwnerData, present: OwnerData, new_id: UUID
) -> tuple[bool, list[LeftBehind]]:
    old = data.position

    if old is None:
        return False, []

    length = load_lengths(db, [new_id])[new_id]
    reason: LeftBehindReason | None = None

    if db.get_one(Content, new_id).media_kind != "video":
        reason = "not_a_video"
    elif present.position is not None:
        reason = "already_there"
    elif length.duration_ms is not None and old.position_ms > length.duration_ms:
        reason = "beyond_the_end"

    if reason is not None:
        return False, [LeftBehind(kind="position", position_ms=old.position_ms, reason=reason)]

    db.add(
        PlaybackPosition(
            content_id=new_id,
            position_ms=old.position_ms,
            duration_ms=length.duration_ms,
            finished=length.is_finished(old.position_ms),
            dismissed_at=old.dismissed_at,
            updated_at=old.updated_at,
        )
    )
    db.delete(old)

    return True, []


def _still_being_read() -> Conflict:
    return Conflict("The new version is still being read. Try again in a moment.", code="version_not_ready")


def _recording_of(db: Session, content_id: UUID) -> UUID | None:
    return db.scalar(
        select(Recording.id)
        .join(Rendition, Rendition.recording_id == Recording.id)
        .where(Rendition.content_id == content_id)
    )
