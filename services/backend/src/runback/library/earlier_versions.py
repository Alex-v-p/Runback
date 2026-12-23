"""What belongs to bytes that were replaced at a path, and moving it to the new ones on request.

Nothing ever moves by itself: the new file may show something else at the same second or page.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from runback.core.db import Json
from runback.core.errors import Conflict, NotFound
from runback.documents.models import DocumentInfo
from runback.games.models import Recording, Rendition
from runback.library.bookmarks import find_taken_seconds, is_page_taken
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

# Before, after
type Moved = tuple[Any, Any]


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

    kind: Literal["bookmark", "note", "position"]
    bookmark_id: UUID | None = None
    note_id: UUID | None = None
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
        position=_load_position(db, content_id),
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

    _require_gone(db, given.from_content_id)

    return _move_owner_data(db, entry, given.from_content_id, entry.content_id, given.pages)


def _require_gone(db: Session, content_id: UUID) -> None:
    places = find_entries_of_contents(db, [content_id])[content_id]

    if any(place.present for place in places):
        raise Conflict(
            "The earlier version is still in the library elsewhere. Its bookmarks and notes stay there.",
            code="version_still_present",
        )


def _move_owner_data(
    db: Session, entry: Entry, old_id: UUID, new_id: UUID, pages: dict[UUID, int]
) -> CarryOver:
    data = _owner_data(db, entry.id, old_id)
    present = _owner_data(db, entry.id, new_id)
    recording_id = _recording_of(db, new_id)
    _require_read(db, data, new_id, recording_id)

    moved_moments, stayed = _move_seconds(db, data, new_id, recording_id)
    moved_files, stayed_files = _move_files(db, data, present, new_id, pages)
    moved_notes, stayed_notes = _move_notes(data, new_id, recording_id)
    moved_position, stayed_position = _move_position(db, data, present, new_id)
    db.flush()
    event_id = None

    if moved_moments or moved_files or moved_notes or moved_position:
        event = record_change(
            db,
            "file.carried_over",
            target_type="entry",
            target_id=entry.id,
            target_label=entry.name,
            summary=f"Moved your bookmarks, notes and position on {entry.name} to its new version",
            changes={
                "content_id": (old_id, new_id),
                "moments": moved_moments,
                "pages": moved_files,
                "notes": moved_notes,
                "position": moved_position,
            },
        )
        event_id = event.id

    return CarryOver(
        bookmarks=len(moved_moments) + len(moved_files),
        notes=len(moved_notes),
        position=moved_position is not None,
        left_behind=[*stayed, *stayed_files, *stayed_notes, *stayed_position],
        event_id=event_id,
    )


def _require_read(db: Session, data: OwnerData, new_id: UUID, recording_id: UUID | None) -> None:
    """Refuses before anything moves: what fits is only known once the new version was read."""
    media_kind = db.get_one(Content, new_id).media_kind
    has_recording_notes = any(note.recording_id for note in data.notes)
    has_pages = any(bookmark.page_number for bookmark in data.files)

    if media_kind == "video":
        needs_length = bool(data.moments) or data.position is not None
        probe = db.get(MediaProbe, new_id)
        is_probed = probe is not None and probe.state != "pending"
        is_unread = (needs_length and not is_probed) or (
            (needs_length or has_recording_notes) and recording_id is None
        )
    else:
        is_unread = media_kind == "pdf" and has_pages and db.get(DocumentInfo, new_id) is None

    if is_unread:
        raise Conflict(
            "The new version is still being read. Try again in a moment.", code="version_not_ready"
        )


def _move_seconds(
    db: Session, data: OwnerData, new_id: UUID, recording_id: UUID | None
) -> tuple[dict[str, Moved], list[LeftBehind]]:
    """The moved moments with the recording they were on, and the one they are on now."""
    duration_ms = load_lengths(db, [new_id])[new_id].duration_ms
    taken = find_taken_seconds(
        db,
        new_id,
        [moment.start_ms for _, moment in data.moments],
        ignoring=[moment.id for _, moment in data.moments],
    )
    moved: dict[str, Moved] = {}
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
            moved[str(moment.id)] = (moment.recording_id, recording_id)
            moments_service.move_moment(moment, recording_id=recording_id, content_id=new_id)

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
) -> tuple[dict[str, Moved], list[LeftBehind]]:
    """The moved bookmarks with the page they had before and have now; null for a whole file."""
    has_pages = any(bookmark.page_number for bookmark in data.files)
    document = db.get(DocumentInfo, new_id)
    page_count = (document.page_count if document else 0) if has_pages else None
    taken = {bookmark.page_number for bookmark in present.files}
    moved: dict[str, Moved] = {}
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
            moved[str(bookmark.id)] = (old_page, new_page)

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


def _move_notes(
    data: OwnerData, new_id: UUID, recording_id: UUID | None
) -> tuple[dict[str, Moved], list[LeftBehind]]:
    """The moved notes with the recording they were on, and the one they are on now."""
    moved: dict[str, Moved] = {}
    stayed: list[LeftBehind] = []

    for note in data.notes:
        if note.recording_id is not None and recording_id is None:
            # Without a recording, no list would show it any more.
            stayed.append(LeftBehind(kind="note", note_id=note.id, reason="not_a_video"))
            continue

        new_recording_id = recording_id if note.recording_id else None
        moved[str(note.id)] = (note.recording_id, new_recording_id)
        note.content_id = new_id
        note.recording_id = new_recording_id

    return moved, stayed


def _move_position(
    db: Session, data: OwnerData, present: OwnerData, new_id: UUID
) -> tuple[Json | None, list[LeftBehind]]:
    """What undoing needs to know about the moved position."""
    old = data.position

    if old is None:
        return None, []

    length = load_lengths(db, [new_id])[new_id]
    reason: LeftBehindReason | None = None

    if db.get_one(Content, new_id).media_kind != "video":
        reason = "not_a_video"
    elif present.position is not None:
        reason = "already_there"
    elif length.duration_ms is not None and old.position_ms > length.duration_ms:
        reason = "beyond_the_end"

    if reason is not None:
        return None, [LeftBehind(kind="position", position_ms=old.position_ms, reason=reason)]

    moved = {
        "position_ms": old.position_ms,
        "dismissed_at": old.dismissed_at,
        "updated_at": old.updated_at,
        # Before and after: these depend on the version.
        "duration_ms": (old.duration_ms, length.duration_ms),
        "finished": (old.finished, length.is_finished(old.position_ms)),
    }
    _replace_position(db, old, new_id, moved)

    return moved, []


def _replace_position(db: Session, old: PlaybackPosition, new_id: UUID, moved: Json) -> None:
    db.add(
        PlaybackPosition(
            content_id=new_id,
            position_ms=old.position_ms,
            duration_ms=moved["duration_ms"][1],
            finished=moved["finished"][1],
            dismissed_at=old.dismissed_at,
            updated_at=old.updated_at,
        )
    )
    db.delete(old)


def _load_position(db: Session, content_id: UUID) -> PlaybackPosition | None:
    # Positions are saved with an upsert, which the session does not see.
    return db.get(PlaybackPosition, content_id, populate_existing=True)


def _recording_of(db: Session, content_id: UUID) -> UUID | None:
    return db.scalar(
        select(Recording.id)
        .join(Rendition, Rendition.recording_id == Recording.id)
        .where(Rendition.content_id == content_id)
    )


# ---------------------------------------------------------------- undoing, and doing it again


def undo_carry_over(
    db: Session, entry_id: UUID, changes: Json, *, event_id: UUID, again: bool = False
) -> tuple[UUID, bool]:
    """Moves exactly what one event moved back, when all of it is still where it was put.

    `changes` is what that event recorded. With `again`, that event was itself an undo, so this
    carries the same things over once more. Returns the new event, and whether the position had to
    stay because the owner has watched since.
    """
    changes = _reversed(changes)
    from_id, to_id = (UUID(value) for value in changes["content_id"])
    entry = db.scalars(select(Entry).where(Entry.id == entry_id).with_for_update()).one()

    if again:
        if entry.content_id != to_id:
            raise _changed_since()

        _require_gone(db, from_id)

    has_marks = bool(changes["moments"] or changes["pages"] or changes["notes"])
    _move_marks_back(db, entry_id, changes, from_id, to_id)
    position_moved = _move_position_back(db, changes["position"], from_id, to_id)
    position_left = changes["position"] is not None and not position_moved

    if not has_marks and not position_moved:
        raise _changed_since()

    db.flush()
    destination = "to its new version" if again else "back to its earlier version"
    event = record_change(
        db,
        "file.carried_over" if again else "file.carry_over_undone",
        target_type="entry",
        target_id=entry_id,
        target_label=entry.name,
        summary=f"Moved your bookmarks, notes and position on {entry.name} {destination}",
        changes={**changes, "position": changes["position"] if position_moved else None},
        corrects_event_id=event_id,
    )

    return event.id, position_left


def _reversed(changes: Json) -> Json:
    """The same move in the other direction."""

    def swap(pairs: dict[str, list[Any]]) -> dict[str, Moved]:
        return {key: (after, before) for key, (before, after) in pairs.items()}

    position: Json | None = changes["position"]

    if position is not None:
        both_ways = {name: position[name] for name in ("duration_ms", "finished")}
        position = {**position, **swap(both_ways)}

    versions = changes["content_id"]

    return {
        "content_id": (versions["after"], versions["before"]),
        "moments": swap(changes["moments"]),
        "pages": swap(changes["pages"]),
        "notes": swap(changes["notes"]),
        "position": position,
    }


def _move_marks_back(db: Session, entry_id: UUID, changes: Json, from_id: UUID, to_id: UUID) -> None:
    moments = db.scalars(
        select(Moment).where(
            Moment.id.in_(changes["moments"]), Moment.content_id == from_id, Moment.deleted_at.is_(None)
        )
    ).all()
    bookmarks = db.scalars(
        select(Bookmark).where(
            Bookmark.id.in_(changes["pages"]), Bookmark.content_id == from_id, Bookmark.deleted_at.is_(None)
        )
    ).all()
    notes = db.scalars(
        select(Note).where(
            Note.id.in_(changes["notes"]), Note.content_id == from_id, Note.deleted_at.is_(None)
        )
    ).all()
    is_complete = (
        len(moments) == len(changes["moments"])
        and len(bookmarks) == len(changes["pages"])
        and len(notes) == len(changes["notes"])
    )

    if not is_complete:
        raise _changed_since()

    # The other version may have been back in the meantime, and marked again.
    taken_seconds = find_taken_seconds(
        db,
        to_id,
        [moment.start_ms for moment in moments],
        ignoring=[moment.id for moment in moments],
    )
    pages = [page for _, page in changes["pages"].values() if page is not None]

    if taken_seconds or any(is_page_taken(db, entry_id, to_id, page) for page in pages):
        raise Conflict(
            "There is a newer bookmark on the same place, so this cannot be undone.",
            code="already_bookmarked",
        )

    # The recording of the bytes can have changed since, when a pair of copies was confirmed.
    recording_id = _recording_of(db, to_id)

    for moment in moments:
        recorded = changes["moments"][str(moment.id)][1]
        moments_service.move_moment(moment, recording_id=recording_id or UUID(recorded), content_id=to_id)

    for bookmark in bookmarks:
        bookmark.content_id = to_id
        bookmark.page_number = changes["pages"][str(bookmark.id)][1]

    for note in notes:
        recorded = changes["notes"][str(note.id)][1]
        note.content_id = to_id
        note.recording_id = (recording_id or UUID(recorded)) if recorded else None


def _move_position_back(db: Session, moved: Json | None, from_id: UUID, to_id: UUID) -> bool:
    """False when there is nothing to move, or when either version was watched since."""
    if moved is None:
        return False

    current = _load_position(db, from_id)

    if current is None or _load_position(db, to_id) is not None:
        return False

    dismissed_at = moved["dismissed_at"] and datetime.fromisoformat(moved["dismissed_at"])
    is_unchanged = (
        current.position_ms == moved["position_ms"]
        and current.updated_at == datetime.fromisoformat(moved["updated_at"])
        and current.dismissed_at == dismissed_at
    )

    if is_unchanged:
        _replace_position(db, current, to_id, moved)

    return is_unchanged


def _changed_since() -> Conflict:
    return Conflict("Some of it has changed since, so this cannot be undone.", code="changed_since")
