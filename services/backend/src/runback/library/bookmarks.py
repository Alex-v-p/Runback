"""The owner's marks on a second in a recording, on a whole file or on a page of a PDF.

A bookmark on a second is a row that points at a moment; name and note are on the moment, so that
search and recaps later use the same ones.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Select, func, or_, select, text, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from runback.core import clock
from runback.core.db import Json
from runback.core.errors import Conflict, InvalidRequest, NotFound
from runback.core.ids import new_id
from runback.core.pagination import Page
from runback.documents.models import DocumentInfo
from runback.games.models import Recording, Rendition
from runback.library.history import changed_fields, clock_text, record_change
from runback.library.inputs import (
    BULK_LIMIT,
    Milliseconds,
    OptionalNoteText,
    OptionalTitle,
    PageNumber,
)
from runback.library.items import LibraryItem, load_items
from runback.library.locations import Location, locate_contents
from runback.library.models import LIVE_ON_FILE, LIVE_ON_PAGE, Bookmark
from runback.library.paging import make_cursor, read_cursor_values, read_instant
from runback.library.timeline import (
    current_recording_id,
    load_lengths,
    load_timeline,
    load_timelines,
)
from runback.moments import service as moments_service
from runback.moments.models import Moment
from runback.sources.models import Entry

BookmarkTarget = Literal["moment", "file", "page"]


# ---------------------------------------------------------------- what the API takes and returns


class BookmarkInput(BaseModel):
    """Either a second in a video (`content_id`, `position_ms`) or a file (`entry_id`), with
    `page_number` for one page of a PDF. A name and a note can come later.
    """

    model_config = ConfigDict(extra="forbid")

    content_id: UUID | None = None
    position_ms: Milliseconds | None = None
    entry_id: UUID | None = None
    page_number: PageNumber | None = None
    title: OptionalTitle = None
    note: OptionalNoteText = None

    @model_validator(mode="after")
    def _has_one_target(self) -> Self:
        is_second = self.content_id is not None and self.position_ms is not None
        is_partial = (self.content_id is None) != (self.position_ms is None)

        if is_partial or is_second == (self.entry_id is not None):
            raise ValueError("choose a second in a video, or a file")

        if self.page_number is not None and self.entry_id is None:
            raise ValueError("a page needs a file")

        return self


class BookmarkText(BaseModel):
    """Fields that are left out stay as they are; an empty one is cleared."""

    model_config = ConfigDict(extra="forbid")

    title: OptionalTitle = None
    note: OptionalNoteText = None


class BulkBookmarkInput(BaseModel):
    entry_ids: list[UUID] = Field(min_length=1, max_length=BULK_LIMIT)


class LibraryBookmark(BaseModel):
    id: UUID
    target: BookmarkTarget
    title: str | None
    note: str | None
    created_at: datetime
    updated_at: datetime
    recording_id: UUID | None
    content_id: UUID | None = Field(description="The version it was made in.")
    position_ms: int | None = Field(description="On the timeline of `content_id`.")
    shown_position_ms: int | None = Field(
        description="On the timeline of the version asked for; null when the two were not compared, "
        "or when that version does not show this second."
    )
    page_number: int | None
    item: LibraryItem | None = Field(description="The file, also when it is hidden or gone.")
    earlier_version: bool = Field(description="The file has other bytes now than when it was marked.")


class BookmarkChange(BaseModel):
    bookmark: LibraryBookmark
    event_id: UUID | None = Field(description="Give it to undo; null when nothing changed.")


class BulkBookmarkChange(BaseModel):
    added: int
    already_bookmarked: int
    event_id: UUID | None


class BookmarkRemoval(BaseModel):
    text_removed: bool = Field(description="A name or note went with it. Undoing brings it back.")
    event_id: UUID


class BookmarkListQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recording_id: UUID | None = None
    content_id: UUID | None = Field(None, description="Also give the positions in this version.")
    entry_id: UUID | None = Field(None, description="Bookmarks on this file and its pages.")
    target: list[BookmarkTarget] = Field(default_factory=list, max_length=3)
    limit: int = Field(50, ge=1, le=200)
    cursor: str | None = Field(None, max_length=8192)


# ---------------------------------------------------------------- adding


def add_bookmark(db: Session, given: BookmarkInput) -> BookmarkChange:
    """Asking again for the same place returns the bookmark that is there."""
    if given.entry_id is not None:
        bookmark, added = _mark_file(db, _file_to_mark(db, given.entry_id), given.page_number)
    else:
        assert given.content_id is not None
        assert given.position_ms is not None
        bookmark, added = _mark_second(db, given.content_id, given.position_ms)

    text_given = {name: value for name, value in (("title", given.title), ("note", given.note)) if value}
    holder = _text_holder(db, bookmark)

    if any(getattr(holder, name) not in (None, value) for name, value in text_given.items()):
        raise Conflict(
            "This place already has a bookmark with another name or note. Edit that one instead.",
            code="already_bookmarked",
        )

    if not added:
        changed = change_bookmark(db, bookmark.id, text_given)
        return changed

    for name, value in text_given.items():
        setattr(holder, name, value)

    db.flush()
    event = record_change(
        db,
        "bookmark.added",
        target_type="bookmark",
        target_id=bookmark.id,
        facts=_place_of_then(db, bookmark),
        target_label=holder.title,
        summary=f"Bookmarked {_describe(db, bookmark)}",
        changes={"title": (None, holder.title), "note": (None, holder.note)},
    )

    return BookmarkChange(bookmark=load_bookmark(db, bookmark.id), event_id=event.id)


def bookmark_files(db: Session, entry_ids: Collection[UUID]) -> BulkBookmarkChange:
    """All or nothing. Files that have a bookmark already keep it unchanged."""
    entries = [_file_to_mark(db, entry_id) for entry_id in dict.fromkeys(entry_ids)]
    added = [
        (entry, bookmark) for entry in entries for bookmark, is_new in [_mark_file(db, entry, None)] if is_new
    ]

    if not added:
        return BulkBookmarkChange(added=0, already_bookmarked=len(entries), event_id=None)

    group_id = new_id()
    count = "1 file" if len(added) == 1 else f"{len(added)} files"
    event = record_change(
        db,
        "bookmarks.added",
        target_type="bookmark_group",
        target_id=group_id,
        target_label=None,
        summary=f"Bookmarked {count}",
        changes={"bookmark_ids": [bookmark.id for _, bookmark in added]},
    )

    for entry, bookmark in added:
        record_change(
            db,
            "bookmark.added",
            target_type="bookmark",
            target_id=bookmark.id,
            target_label=None,
            summary=f"Bookmarked {entry.name}",
            changes={"title": (None, None), "note": (None, None)},
            parent_event_id=event.id,
        )

    return BulkBookmarkChange(
        added=len(added), already_bookmarked=len(entries) - len(added), event_id=event.id
    )


def _file_to_mark(db: Session, entry_id: UUID) -> Entry:
    entry = db.get(Entry, entry_id)

    if entry is None or entry.kind != "file":
        raise NotFound("This file is not in the library.")

    return entry


def _mark_file(db: Session, entry: Entry, page_number: int | None) -> tuple[Bookmark, bool]:
    if page_number is not None:
        _check_page(db, entry, page_number)

    # The version is kept for a whole file too: it shows that the file changed since.
    values = {"entry_id": entry.id, "content_id": entry.content_id, "page_number": page_number}
    existing = select(Bookmark).where(
        Bookmark.entry_id == entry.id,
        Bookmark.deleted_at.is_(None),
        Bookmark.left_behind_at.is_(None),
        # The database allows one per version of the file. Until the marks of an earlier version are copied
        # instead of moved, one for the whole file is enough, whatever version it was made in.
        Bookmark.page_number.is_(None)
        if page_number is None
        else (Bookmark.page_number == page_number) & (Bookmark.content_id == entry.content_id),
    )
    earlier = db.scalars(existing).first()

    if earlier is not None:
        return earlier, False

    now = clock.now()
    statement = insert(Bookmark).values(id=new_id(), created_at=now, updated_at=now, **values)

    if page_number is None:
        statement = statement.on_conflict_do_nothing(
            index_elements=[Bookmark.entry_id, Bookmark.content_id],
            index_where=text(LIVE_ON_FILE),
        )
    else:
        statement = statement.on_conflict_do_nothing(
            index_elements=[Bookmark.entry_id, Bookmark.content_id, Bookmark.page_number],
            index_where=text(LIVE_ON_PAGE),
        )

    added = db.scalars(statement.returning(Bookmark)).one_or_none()

    if added is not None:
        return added, True

    return db.scalars(existing).one(), False


def _check_page(db: Session, entry: Entry, page_number: int) -> None:
    if entry.media_kind != "pdf" or entry.content_id is None:
        raise InvalidRequest("Only a PDF that has been read has pages.", code="no_pages")

    document = db.get(DocumentInfo, entry.content_id)
    page_count = document.page_count if document else None

    if page_count is not None and page_number > page_count:
        pages = "1 page" if page_count == 1 else f"{page_count} pages"
        raise InvalidRequest(f"This PDF has {pages}.", code="page_out_of_range")


def _mark_second(db: Session, content_id: UUID, position_ms: int) -> tuple[Bookmark, bool]:
    timeline = load_timeline(db, content_id)
    duration_ms = load_lengths(db, [content_id])[content_id].duration_ms

    if duration_ms is not None and position_ms > duration_ms:
        raise InvalidRequest(
            f"This recording ends at {clock_text(duration_ms)}.", code="position_out_of_range"
        )

    # A repeated request waits here, and then finds the bookmark of the first.
    db.execute(
        select(Recording.id).where(Recording.id == timeline.recording_id).with_for_update(key_share=True)
    )
    moment = moments_service.find_or_create_owner_moment(
        db,
        recording_id=timeline.recording_id,
        content_id=content_id,
        start_ms=position_ms,
        same_places=timeline.places(position_ms, content_id),
    )
    existing = db.scalar(
        select(Bookmark).where(Bookmark.moment_id == moment.id, Bookmark.deleted_at.is_(None))
    )

    if existing is not None:
        return existing, False

    bookmark = Bookmark(moment_id=moment.id)
    db.add(bookmark)
    db.flush()

    return bookmark, True


# ---------------------------------------------------------------- changing and removing


def change_bookmark(
    db: Session, bookmark_id: UUID, values: dict[str, Any], *, corrects_event_id: UUID | None = None
) -> BookmarkChange:
    """`values` holds only the fields to change."""
    bookmark = _live_bookmark(db, bookmark_id)
    holder = _text_holder(db, bookmark)
    changes = changed_fields(holder, values)

    if not changes:
        return BookmarkChange(bookmark=load_bookmark(db, bookmark_id), event_id=None)

    for name, (_, value) in changes.items():
        setattr(holder, name, value)

    bookmark.updated_at = clock.now()
    db.flush()
    event = record_change(
        db,
        "bookmark.changed",
        target_type="bookmark",
        target_id=bookmark.id,
        facts=_place_of_then(db, bookmark),
        target_label=holder.title,
        summary=f"Changed the bookmark on {_describe(db, bookmark)}",
        changes=changes,
        corrects_event_id=corrects_event_id,
    )

    return BookmarkChange(bookmark=load_bookmark(db, bookmark_id), event_id=event.id)


def remove_bookmark(
    db: Session,
    bookmark_id: UUID,
    *,
    parent_event_id: UUID | None = None,
    corrects_event_id: UUID | None = None,
) -> BookmarkRemoval:
    """Its moment goes too when the owner made it and nothing else uses it."""
    bookmark = _live_bookmark(db, bookmark_id)
    holder = _text_holder(db, bookmark)
    summary = f"Removed the bookmark on {_describe(db, bookmark)}"
    bookmark.deleted_at = clock.now()
    moment_removed = isinstance(holder, Moment) and moments_service.remove_unused_owner_moment(db, holder)
    db.flush()
    event = record_change(
        db,
        "bookmark.removed",
        target_type="bookmark",
        target_id=bookmark.id,
        facts=_place_of_then(db, bookmark),
        target_label=holder.title,
        summary=summary,
        changes={
            "title": (holder.title, None),
            "note": (holder.note, None),
            "moment_removed": moment_removed,
        },
        parent_event_id=parent_event_id,
        corrects_event_id=corrects_event_id,
    )
    has_text = holder.title is not None or holder.note is not None
    text_removed = has_text and (moment_removed or isinstance(holder, Bookmark))

    return BookmarkRemoval(text_removed=text_removed, event_id=event.id)


def restore_bookmark(
    db: Session,
    bookmark_id: UUID,
    *,
    parent_event_id: UUID | None = None,
    corrects_event_id: UUID | None = None,
) -> BookmarkChange:
    """Brings back a removed bookmark with its name and note."""
    bookmark = db.scalar(select(Bookmark).where(Bookmark.id == bookmark_id).with_for_update())

    if bookmark is None:
        raise NotFound("This bookmark is not in the library.")

    if bookmark.deleted_at is None:
        return BookmarkChange(bookmark=load_bookmark(db, bookmark_id), event_id=None)

    if _place_is_taken(db, bookmark):
        raise Conflict("There is a newer bookmark on the same place.", code="already_bookmarked")

    holder = _text_holder(db, bookmark)
    bookmark.deleted_at = None

    if isinstance(holder, Moment):
        moments_service.restore_moment(holder)

    db.flush()
    event = record_change(
        db,
        "bookmark.restored",
        target_type="bookmark",
        target_id=bookmark.id,
        facts=_place_of_then(db, bookmark),
        target_label=holder.title,
        summary=f"Brought back the bookmark on {_describe(db, bookmark)}",
        changes={"title": (None, holder.title), "note": (None, holder.note)},
        parent_event_id=parent_event_id,
        corrects_event_id=corrects_event_id,
    )

    return BookmarkChange(bookmark=load_bookmark(db, bookmark_id), event_id=event.id)


def _place_is_taken(db: Session, bookmark: Bookmark) -> bool:
    if bookmark.moment_id is not None:
        moment = db.get_one(Moment, bookmark.moment_id)

        return bool(find_taken_seconds(db, moment.content_id, [moment.start_ms]))

    assert bookmark.entry_id is not None

    if bookmark.page_number is not None:
        assert bookmark.content_id is not None

        return is_page_taken(db, bookmark.entry_id, bookmark.content_id, bookmark.page_number)

    # A whole file has one bookmark, whatever version it was made in.
    on_the_file = select(Bookmark.id).where(
        Bookmark.deleted_at.is_(None),
        Bookmark.left_behind_at.is_(None),
        Bookmark.entry_id == bookmark.entry_id,
        Bookmark.page_number.is_(None),
    )

    return db.scalar(on_the_file) is not None


def is_page_taken(db: Session, entry_id: UUID, content_id: UUID, page_number: int) -> bool:
    """Whether a live bookmark is on this page of this version."""
    on_the_page = select(Bookmark.id).where(
        Bookmark.deleted_at.is_(None),
        Bookmark.left_behind_at.is_(None),
        Bookmark.entry_id == entry_id,
        Bookmark.content_id == content_id,
        Bookmark.page_number == page_number,
    )

    return db.scalar(on_the_page) is not None


def find_taken_seconds(
    db: Session, content_id: UUID, positions: Collection[int], *, ignoring: Collection[UUID] = ()
) -> set[int]:
    """The positions that have a live bookmark, in this content or in a copy on the same timeline.

    `ignoring` holds moments that do not count, such as the ones that are being moved.
    """
    if not positions:
        return set()

    timeline = load_timelines(db, {content_id}).get(content_id)
    position_by_place = {
        place: position_ms
        for position_ms in positions
        for place in (
            timeline.places(position_ms, content_id) if timeline else {content_id: position_ms}
        ).items()
    }
    taken = db.execute(
        select(Moment.content_id, Moment.start_ms)
        .join(Bookmark, Bookmark.moment_id == Moment.id)
        .where(
            Bookmark.deleted_at.is_(None),
            Moment.deleted_at.is_(None),
            Moment.id.not_in(ignoring),
            tuple_(Moment.content_id, Moment.start_ms).in_(position_by_place),
        )
    )

    return {position_by_place[(place_id, start_ms)] for place_id, start_ms in taken}


def _live_bookmark(db: Session, bookmark_id: UUID) -> Bookmark:
    # Locked, so two edits at once are recorded one after the other.
    bookmark = db.scalar(
        select(Bookmark).where(Bookmark.id == bookmark_id, Bookmark.deleted_at.is_(None)).with_for_update()
    )

    if bookmark is None:
        raise NotFound("This bookmark is not in the library.")

    return bookmark


def _text_holder(db: Session, bookmark: Bookmark) -> Bookmark | Moment:
    return bookmark if bookmark.moment_id is None else db.get_one(Moment, bookmark.moment_id)


def _place_of_then(db: Session, bookmark: Bookmark) -> Json:
    """The second or page, for the sentence. The second is on the clock of the version it was made in."""
    if bookmark.moment_id is None:
        return {"content_id": bookmark.content_id, "page_number": bookmark.page_number}

    moment = db.get_one(Moment, bookmark.moment_id)

    return {"content_id": moment.content_id, "position_ms": moment.start_ms}


def _describe(db: Session, bookmark: Bookmark) -> str:
    if bookmark.moment_id is None:
        name = db.get_one(Entry, bookmark.entry_id).name

        return name if bookmark.page_number is None else f"page {bookmark.page_number} of {name}"

    moment = db.get_one(Moment, bookmark.moment_id)
    location = locate_contents(db, [moment.content_id]).get(moment.content_id)
    name = db.get_one(Entry, location.entry_id).name if location else "a recording"

    return f"{clock_text(moment.start_ms)} in {name}"


# ---------------------------------------------------------------- reading


@dataclass(frozen=True)
class MarkedPlace:
    """What a bookmark points at, with the moment when it is a second."""

    bookmark: Bookmark
    moment: Moment | None

    @property
    def content_id(self) -> UUID | None:
        return self.moment.content_id if self.moment else self.bookmark.content_id


def select_bookmarks() -> Select[Bookmark, Moment]:
    """Live bookmarks, newest first."""
    return (
        select(Bookmark, Moment)
        .outerjoin(Moment, Moment.id == Bookmark.moment_id)
        .where(Bookmark.deleted_at.is_(None))
        .order_by(Bookmark.created_at.desc(), Bookmark.id.desc())
    )


def list_bookmarks(db: Session, query: BookmarkListQuery) -> Page[LibraryBookmark]:
    """Bookmarks on hidden files are listed too, marked by their item."""
    statement = select_bookmarks()

    if query.recording_id is not None:
        recording_id = current_recording_id(db, query.recording_id)
        contents = select(Rendition.content_id).where(Rendition.recording_id == recording_id)
        statement = statement.where(Moment.content_id.in_(contents))

    if query.entry_id is not None:
        statement = statement.where(Bookmark.entry_id == query.entry_id)

    if query.target:
        kinds = {
            "moment": Bookmark.moment_id.is_not(None),
            "file": Bookmark.entry_id.is_not(None) & Bookmark.page_number.is_(None),
            "page": Bookmark.page_number.is_not(None),
        }
        statement = statement.where(or_(*(kinds[target] for target in query.target)))

    total = db.scalar(select(func.count()).select_from(statement.order_by(None).subquery()))

    if query.cursor is not None:
        last_time, last_id = read_cursor_values("bookmarks", [read_instant, UUID], query.cursor)
        statement = statement.where(tuple_(Bookmark.created_at, Bookmark.id) < tuple_(last_time, last_id))

    rows = db.execute(statement.limit(query.limit + 1)).all()
    page = [MarkedPlace(bookmark, moment) for bookmark, moment in rows[: query.limit]]
    last = page[-1].bookmark if len(rows) > query.limit else None

    return Page[LibraryBookmark](
        items=load_bookmarks(db, page, shown_in=query.content_id),
        next_cursor=make_cursor("bookmarks", [last.created_at, last.id]) if last else None,
        total=total,
    )


def load_bookmark(db: Session, bookmark_id: UUID) -> LibraryBookmark:
    row = db.execute(select_bookmarks().where(Bookmark.id == bookmark_id)).one_or_none()

    if row is None:
        raise NotFound("This bookmark is not in the library.")

    return load_bookmarks(db, [MarkedPlace(row[0], row[1])])[0]


def load_bookmarks(
    db: Session, places: Sequence[MarkedPlace], *, shown_in: UUID | None = None
) -> list[LibraryBookmark]:
    moment_contents = {place.moment.content_id for place in places if place.moment}
    locations = locate_contents(db, moment_contents)
    timelines = load_timelines(db, moment_contents)
    shown_length_ms = load_lengths(db, [shown_in])[shown_in].duration_ms if shown_in else None
    entry_ids = {location.entry_id for location in locations.values()}
    entry_ids |= {place.bookmark.entry_id for place in places if place.bookmark.entry_id}
    items = {item.id: item for item in load_items(db, list(entry_ids))}
    result = []

    for place in places:
        moment = place.moment
        location = locations.get(moment.content_id) if moment else None
        entry_id = location.entry_id if location else place.bookmark.entry_id
        item = items.get(entry_id) if entry_id else None
        # The recording follows from the bytes: it changes when a pair of copies is confirmed.
        timeline = timelines.get(moment.content_id) if moment else None
        shown_position_ms = None

        if moment is not None and timeline is not None:
            shown_position_ms = timeline.convert(
                moment.start_ms, moment.content_id, shown_in or moment.content_id
            )

        is_beyond_the_end = (
            shown_position_ms is not None
            and shown_length_ms is not None
            and shown_position_ms > shown_length_ms
        )

        if is_beyond_the_end:
            shown_position_ms = None

        holder = moment or place.bookmark
        result.append(
            LibraryBookmark(
                id=place.bookmark.id,
                target=_target(place.bookmark),
                title=holder.title,
                note=holder.note,
                created_at=place.bookmark.created_at,
                updated_at=place.bookmark.updated_at,
                recording_id=timeline.recording_id if timeline else None,
                content_id=place.content_id,
                position_ms=moment.start_ms if moment else None,
                shown_position_ms=shown_position_ms,
                page_number=place.bookmark.page_number,
                item=item,
                earlier_version=_is_earlier_version(place, item, location),
            )
        )

    return result


def _is_earlier_version(place: MarkedPlace, item: LibraryItem | None, location: Location | None) -> bool:
    if place.moment is not None:
        return location is not None and location.replaced

    marked = place.bookmark.content_id

    return item is not None and marked is not None and marked != item.content_id


def _target(bookmark: Bookmark) -> BookmarkTarget:
    if bookmark.moment_id is not None:
        return "moment"

    return "file" if bookmark.page_number is None else "page"
