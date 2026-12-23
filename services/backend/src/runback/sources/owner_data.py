"""The owner's work on a file, and moving it when a file gets another record or other bytes.

Bookmarks, notes and corrections belong to other features. This module still reads and writes their
tables: which bytes a file holds is decided here, and moving the work of one file must succeed or fail
as a whole. It is the only place in `sources` that does so.

Every move returns the ids it touched, so that undoing it takes back exactly those rows.
"""

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, func, or_, select, update
from sqlalchemy.orm import InstrumentedAttribute, Session, aliased

from runback.core.db import Base, Json
from runback.documents.models import DocumentInfo
from runback.games.models import CompanionLink, GameRule, Playthrough, Recording, Rendition
from runback.library.inputs import NOTE_LENGTH
from runback.library.models import Bookmark, Note, OpenedItem, PlaybackPosition
from runback.media.models import MediaProbe
from runback.moments.models import Moment
from runback.sources.models import Entry

# What the owner can set on a recording, in groups that belong together: the column that says who set
# it, and the values it is about.
TITLE_FIELDS = ("title",)
DATE_FIELDS = ("recorded_local", "recorded_precision", "recorded_origin")
PLAYTHROUGH_FIELDS = ("playthrough_id", "playthrough_origin", "position")
FIELDS_BY_NAME = {"title": TITLE_FIELDS, "date": DATE_FIELDS, "playthrough": PLAYTHROUGH_FIELDS}

PAGE_TEXT_FIELDS = ("title", "note")
# The texts before and after go into one event of the history, which holds 128 KiB.
MAX_JOINED_BYTES = 64 * 1024

POSITION_FIELDS = ("position_ms", "duration_ms", "finished", "dismissed_at", "updated_at")


@dataclass(frozen=True)
class OwnerData:
    """How much of the owner's work sits on one version of a file."""

    bookmarks: int = 0
    notes: int = 0
    has_position: bool = False
    corrections: int = 0

    def __bool__(self) -> bool:
        return bool(self.bookmarks or self.notes or self.has_position or self.corrections)


# ---------------------------------------------------------------- counting


def on_content(db: Session, content_id: UUID) -> OwnerData:
    """Everything, for the version that is there now."""
    recording = _recording_of(db, content_id)

    return OwnerData(
        bookmarks=_count(db, Moment, _owner_moments(content_id))
        + _count(db, Bookmark, _page_bookmarks(content_id)),
        notes=_count(db, Note, _notes(content_id, recording)),
        has_position=db.get(PlaybackPosition, content_id) is not None,
        corrections=0
        if recording is None
        else len(_owner_groups(recording)) + _count(db, GameRule, _rules_of(recording.id)),
    )


def left_on(db: Session, content_id: UUID, current_content_id: UUID | None) -> OwnerData:
    """What an earlier version has and the current one misses.

    Work on the whole recording is not left behind while another file still shows that recording, and
    neither is a value that the owner also set for the current version. The same goes for a page they also
    marked there, unless the earlier bookmark has a title or note that the newer one lacks.
    """
    recording = _recording_of(db, content_id)
    current = None if current_content_id is None else _recording_of(db, current_content_id)
    set_again = [] if current is None else _owner_groups(current)
    has_newer_position = (
        current_content_id is not None and db.get(PlaybackPosition, current_content_id) is not None
    )

    if is_shown_by_a_file(db, content_id):
        recording = None

    missed_pages = _page_bookmarks(content_id)

    if current_content_id is not None:
        missed_pages = and_(missed_pages, ~_page_is_marked(current_content_id, with_same_text=True))

    groups = [] if recording is None else _owner_groups(recording)
    missed_groups = [group for group in groups if group not in set_again]

    return OwnerData(
        bookmarks=_count(db, Moment, _owner_moments(content_id)) + _count(db, Bookmark, missed_pages),
        notes=_count(db, Note, _notes(content_id, recording)),
        has_position=db.get(PlaybackPosition, content_id) is not None and not has_newer_position,
        corrections=len(missed_groups)
        + (0 if recording is None else _count(db, GameRule, _rules_of(recording.id))),
    )


def is_held_by_a_file(db: Session, content_ids: Iterable[UUID]) -> bool:
    """Whether a file that is there holds one of these contents."""
    is_held = exists().where(
        Entry.content_id.in_(list(content_ids)), Entry.presence == "present", Entry.joined_into_id.is_(None)
    )

    return db.scalar(select(is_held)) is True


def is_shown_by_a_file(db: Session, content_id: UUID) -> bool:
    """Whether a file that is there holds the recording of this content, in this or another version."""
    recording = _recording_of(db, content_id)

    if recording is None:
        return False

    # Copies may still point at a recording that was merged into this one.
    recording_ids = {recording.id}
    merged = {recording.id}

    while merged:
        merged = set(db.scalars(select(Recording.id).where(Recording.merged_into_id.in_(merged))))
        merged -= recording_ids
        recording_ids |= merged

    contents = db.scalars(select(Rendition.content_id).where(Rendition.recording_id.in_(recording_ids)))

    return is_held_by_a_file(db, contents)


# ---------------------------------------------------------------- moving between two contents


def move_between_contents(
    db: Session, old_content_id: UUID, new_content_id: UUID, *, with_recording: bool
) -> Json:
    """Moves the owner's work to other bytes. What does not fit there stays where it is: a mark after
    the end of the new video, or a second bookmark on the same page. The title and note of such a
    bookmark are added to the one that is there.

    Without `with_recording`, the notes and corrections of the whole recording stay on it, because
    another file still shows it.
    """
    old_recording = _recording_of(db, old_content_id)
    new_recording = _recording_of(db, new_content_id)
    moved: Json = {}

    if new_recording is not None and old_recording is not None:
        moved["moments"] = _repoint(
            db,
            Moment,
            and_(_owner_moments(old_content_id), _fits_in_video(db, new_content_id)),
            {"content_id": new_content_id, "recording_id": new_recording.id},
        )
        moved["notes_on_both"] = _repoint(
            db,
            Note,
            and_(Note.recording_id == old_recording.id, Note.content_id == old_content_id),
            {"recording_id": new_recording.id, "content_id": new_content_id},
        )

        if with_recording and old_recording.id != new_recording.id:
            to_new_recording = {"recording_id": new_recording.id}
            moved["rules"] = _repoint(db, GameRule, _rules_of(old_recording.id), to_new_recording)
            moved["notes_on_recording"] = _repoint(
                db, Note, _notes_on_recording(old_recording.id), to_new_recording
            )
            moved["fields"] = _move_owner_fields(old_recording, new_recording)

    moved["notes"] = _repoint(db, Note, Note.content_id == old_content_id, {"content_id": new_content_id})
    moved["joined_pages"] = _join_page_texts(db, old_content_id, new_content_id)
    moved["pages"] = _repoint(
        db,
        Bookmark,
        and_(
            _page_bookmarks(old_content_id),
            _fits_in_document(db, new_content_id),
            ~_page_is_marked(new_content_id),
        ),
        {"content_id": new_content_id},
    )
    moved["position"] = _move_position(db, old_content_id, new_content_id)
    db.flush()

    return {
        "old_content_id": str(old_content_id),
        "new_content_id": str(new_content_id),
        "old_recording_id": _text_id(old_recording),
        "new_recording_id": _text_id(new_recording),
        "moved": moved,
    }


def count_on_other_recording(db: Session, content_id: UUID, new_content_id: UUID) -> int:
    """The notes and corrections for the whole recording of this content, unless both show the same one."""
    recording = _recording_of(db, content_id)

    if recording is None or recording is _recording_of(db, new_content_id):
        return 0

    return (
        len(_owner_groups(recording))
        + _count(db, GameRule, _rules_of(recording.id))
        + _count(db, Note, _notes_on_recording(recording.id))
    )


def undo_move_between_contents(db: Session, record: Mapping[str, Any]) -> list[str]:
    """What the owner changed on the new version since stays there. Returns the names of those values."""
    old_content_id = UUID(record["old_content_id"])
    new_content_id = UUID(record["new_content_id"])
    moved = record["moved"]
    on_old: dict[str, Any] = {"content_id": old_content_id}
    kept: list[str] = []

    if record["old_recording_id"] is not None and record["new_recording_id"] is not None:
        to_old_recording = {"recording_id": UUID(record["old_recording_id"])}
        _put_back(db, Moment, moved["moments"], {**on_old, **to_old_recording})
        _put_back(db, GameRule, moved.get("rules", []), to_old_recording)
        _put_back(db, Note, moved.get("notes_on_recording", []), to_old_recording)
        _put_back(db, Note, moved["notes_on_both"], {**on_old, **to_old_recording})
        kept += _move_owner_fields_back(
            db,
            db.get_one(Recording, UUID(record["old_recording_id"])),
            db.get_one(Recording, UUID(record["new_recording_id"])),
            moved.get("fields", []),
        )

    _put_back(db, Note, moved["notes"], on_old)
    _put_back(db, Bookmark, moved["pages"], on_old)
    kept += _take_page_texts_back(db, moved.get("joined_pages", []))

    if moved["position"] is not None:
        kept += _move_position_back(db, old_content_id, new_content_id, moved["position"])

    db.flush()

    return kept


def merge_recordings(db: Session, found_content_id: UUID, content_id: UUID) -> UUID | None:
    """The recording that was made for a file that turned out to be a known one. Returns its id."""
    found = _recording_of(db, found_content_id)
    known = _recording_of(db, content_id)

    if found is None or known is None or found.id == known.id:
        return None

    found.merged_into_id = known.id

    return found.id


def has_other_versions(db: Session, content_id: UUID) -> bool:
    """Whether the recording of this content also has other files, because the owner confirmed a copy."""
    recording = _recording_of(db, content_id)

    if recording is None:
        return False

    other = exists().where(Rendition.recording_id == recording.id, Rendition.content_id != content_id)

    return db.scalar(select(other)) is True


def move_judged_content(db: Session, entry_id: UUID, old_content_id: UUID, new_content_id: UUID) -> list[str]:
    """Game corrections on one file name the bytes they were made for. Returns the ids of the changed ones."""
    is_judged = and_(GameRule.entry_id == entry_id, GameRule.content_id == old_content_id)

    return _repoint(db, GameRule, is_judged, {"content_id": new_content_id})


def undo_move_judged_content(db: Session, rule_ids: list[str], old_content_id: UUID) -> None:
    _put_back(db, GameRule, rule_ids, {"content_id": old_content_id})


def split_recording(db: Session, recording_id: UUID) -> None:
    db.get_one(Recording, recording_id).merged_into_id = None


# ---------------------------------------------------------------- moving between two entries


def move_between_entries(db: Session, found_id: UUID, entry_id: UUID) -> Json:
    """Moves what hangs on the file itself, such as a bookmark on a whole PDF."""
    marked = aliased(Bookmark)
    same_page = marked.page_number.is_not_distinct_from(Bookmark.page_number) & (
        marked.content_id.is_not_distinct_from(Bookmark.content_id) | Bookmark.page_number.is_(None)
    )
    already_marked = exists().where(marked.entry_id == entry_id, marked.deleted_at.is_(None), same_page)
    to_entry = {"entry_id": entry_id}

    moved: Json = {
        "bookmarks": _repoint(db, Bookmark, and_(Bookmark.entry_id == found_id, ~already_marked), to_entry),
        "notes": _repoint(db, Note, Note.entry_id == found_id, to_entry),
        "rules": _repoint(db, GameRule, GameRule.entry_id == found_id, to_entry),
        "links": _repoint(db, CompanionLink, CompanionLink.entry_id == found_id, to_entry),
        "opened": False,
    }

    opened = db.get(OpenedItem, found_id)

    if opened is not None and db.get(OpenedItem, entry_id) is None:
        _change_key(db, opened, OpenedItem.entry_id, entry_id)
        moved["opened"] = True

    return {"found_id": str(found_id), "entry_id": str(entry_id), "moved": moved}


def undo_move_between_entries(db: Session, record: Mapping[str, Any]) -> None:
    found_id = UUID(record["found_id"])
    entry_id = UUID(record["entry_id"])
    moved = record["moved"]

    for name, table in (
        ("bookmarks", Bookmark),
        ("notes", Note),
        ("rules", GameRule),
        ("links", CompanionLink),
    ):
        _put_back(db, table, moved[name], {"entry_id": found_id})

    opened = db.get(OpenedItem, entry_id)

    if moved["opened"] and opened is not None and db.get(OpenedItem, found_id) is None:
        _change_key(db, opened, OpenedItem.entry_id, found_id)


# ---------------------------------------------------------------- which rows


def _owner_moments(content_id: UUID) -> ColumnElement[bool]:
    is_bookmarked = exists().where(Bookmark.moment_id == Moment.id, Bookmark.deleted_at.is_(None))

    # A suggestion about the earlier bytes says nothing about other ones, unless the owner marked it.
    return and_(
        Moment.content_id == content_id,
        Moment.deleted_at.is_(None),
        or_(Moment.origin == "owner", is_bookmarked),
    )


def _page_bookmarks(content_id: UUID) -> ColumnElement[bool]:
    return and_(Bookmark.content_id == content_id, Bookmark.deleted_at.is_(None))


def _notes(content_id: UUID, recording: Recording | None) -> ColumnElement[bool]:
    on_file = and_(Note.content_id == content_id, Note.deleted_at.is_(None))

    return on_file if recording is None else or_(on_file, _notes_on_recording(recording.id))


def _notes_on_recording(recording_id: UUID) -> ColumnElement[bool]:
    """Without those about one of its files, which may be another file than the one that was asked about."""
    return and_(Note.recording_id == recording_id, Note.content_id.is_(None), Note.deleted_at.is_(None))


def _rules_of(recording_id: UUID) -> ColumnElement[bool]:
    return and_(GameRule.recording_id == recording_id, GameRule.revoked_at.is_(None))


def _page_is_marked(content_id: UUID, *, with_same_text: bool = False) -> ColumnElement[bool]:
    """Whether the page of a `Bookmark` is also marked in this content."""
    marked = aliased(Bookmark)
    is_marked = exists().where(_is_same_page(marked, content_id))

    return is_marked.where(_has_text_of_bookmark(marked)) if with_same_text else is_marked


def _is_same_page(marked: type[Bookmark], content_id: UUID) -> ColumnElement[bool]:
    return and_(
        marked.entry_id == Bookmark.entry_id,
        marked.content_id == content_id,
        marked.page_number == Bookmark.page_number,
        marked.deleted_at.is_(None),
    )


def _has_text_of_bookmark(marked: type[Bookmark]) -> ColumnElement[bool]:
    """Whether `marked` holds the title and note of `Bookmark`, as `_join_page_texts` leaves them."""
    note = func.coalesce(marked.note, "")

    return and_(
        or_(
            Bookmark.title.is_(None),
            func.coalesce(marked.title, "") == Bookmark.title,
            func.strpos(note, Bookmark.title) > 0,
        ),
        or_(Bookmark.note.is_(None), func.strpos(note, Bookmark.note) > 0),
    )


def _fits_in_video(db: Session, content_id: UUID) -> ColumnElement[bool]:
    duration = db.scalar(select(MediaProbe.duration_ms).where(MediaProbe.content_id == content_id))

    return Moment.start_ms >= 0 if duration is None else Moment.start_ms < duration


def _fits_in_document(db: Session, content_id: UUID) -> ColumnElement[bool]:
    pages = db.scalar(select(DocumentInfo.page_count).where(DocumentInfo.content_id == content_id))

    return Bookmark.page_number >= 1 if pages is None else Bookmark.page_number <= pages


def _recording_of(db: Session, content_id: UUID) -> Recording | None:
    """The recording itself, not one that was merged into another."""
    recording = db.scalars(
        select(Recording)
        .join(Rendition, Rendition.recording_id == Recording.id)
        .where(Rendition.content_id == content_id)
    ).one_or_none()

    while recording is not None and recording.merged_into_id is not None:
        recording = db.get_one(Recording, recording.merged_into_id)

    return recording


# ---------------------------------------------------------------- two bookmarks on one page


def _join_page_texts(db: Session, old_content_id: UUID, new_content_id: UUID) -> list[Json]:
    """Adds the text of a page bookmark to the one the owner made on that page of the new version.

    Returns the text before and after for each changed bookmark. One whose text does not fit is left
    out, so the file stays listed with something left behind.
    """
    newer = aliased(Bookmark)
    pairs = db.execute(
        select(Bookmark, newer)
        .join(newer, _is_same_page(newer, new_content_id))
        .where(_page_bookmarks(old_content_id), ~_has_text_of_bookmark(newer))
        .order_by(Bookmark.entry_id, Bookmark.page_number)
    ).all()
    joined: list[Json] = []
    recorded_bytes = 0

    for old_page, new_page in pairs:
        before = _values(new_page, PAGE_TEXT_FIELDS)
        after = _joined_text(old_page, new_page)
        change = {"bookmark_id": str(new_page.id), "before": before, "after": after}
        change_bytes = len(json.dumps(change, ensure_ascii=False).encode())

        if len(after["note"] or "") > NOTE_LENGTH or recorded_bytes + change_bytes > MAX_JOINED_BYTES:
            continue

        recorded_bytes += change_bytes
        new_page.title = after["title"]
        new_page.note = after["note"]
        joined.append(change)

    return joined


def _joined_text(old_page: Bookmark, new_page: Bookmark) -> Json:
    """The newer title stays; an earlier one that differs goes into the note."""
    title = new_page.title or old_page.title
    parts = [new_page.note or ""]

    if old_page.title and old_page.title != title:
        parts.append(old_page.title)

    if old_page.note and old_page.note not in parts[0]:
        parts.append(old_page.note)

    return {"title": title, "note": "\n\n".join(part for part in parts if part) or None}


def _take_page_texts_back(db: Session, joined: Iterable[Mapping[str, Any]]) -> list[str]:
    was_changed_since = False

    for change in joined:
        bookmark = db.get_one(Bookmark, UUID(change["bookmark_id"]))

        if _values(bookmark, PAGE_TEXT_FIELDS) == change["after"]:
            bookmark.title = change["before"]["title"]
            bookmark.note = change["before"]["note"]
        else:
            was_changed_since = True

    return ["page bookmarks"] if was_changed_since else []


# ---------------------------------------------------------------- values the owner set


def _owner_groups(recording: Recording) -> list[str]:
    """The names of the groups in `FIELDS_BY_NAME` that hold a value of the owner."""
    groups: list[str] = []

    # A title is never suggested: it only exists when the owner gave one.
    if recording.title is not None:
        groups.append("title")

    if recording.recorded_origin == "owner":
        groups.append("date")

    if recording.playthrough_origin == "owner":
        groups.append("playthrough")

    return groups


def _move_owner_fields(old: Recording, new: Recording) -> list[Json]:
    """Moves what the owner set, except where the owner already set it for the new file as well.

    Returns the values before and after for each group, so that undoing can see newer changes.
    """
    already_set = _owner_groups(new)
    moved: list[Json] = []

    for group in _owner_groups(old):
        if group in already_set:
            continue

        fields = FIELDS_BY_NAME[group]
        moved.append({"group": group, "before": _values(new, fields), "after": _values(old, fields)})

        for name in fields:
            setattr(new, name, getattr(old, name))
            setattr(old, name, None)

    return moved


def _move_owner_fields_back(
    db: Session, old: Recording, new: Recording, moved: Iterable[Mapping[str, Any]]
) -> list[str]:
    kept: list[str] = []

    for change in moved:
        group = change["group"]

        if _values(new, FIELDS_BY_NAME[group]) == change["after"]:
            _set_values(db, new, change["before"])
        else:
            kept.append(group)

        if group not in _owner_groups(old):
            _set_values(db, old, change["after"])

    return kept


def _set_values(db: Session, recording: Recording, saved: Mapping[str, Any]) -> None:
    values = dict(saved)

    if values.get("recorded_local") is not None:
        values["recorded_local"] = datetime.fromisoformat(values["recorded_local"])

    if values.get("playthrough_id") is not None:
        values["playthrough_id"] = UUID(values["playthrough_id"])

        if db.get(Playthrough, values["playthrough_id"]) is None:
            # Deleted since: there is nothing to go back to.
            values = dict.fromkeys(PLAYTHROUGH_FIELDS)

    for name, value in values.items():
        setattr(recording, name, value)


def _values(row: Base, names: Iterable[str]) -> Json:
    return {name: _to_json(getattr(row, name)) for name in names}


def _to_json(value: object) -> object:
    if isinstance(value, datetime):
        # A recording's own date has no time zone. The others come back in that of the connection.
        return (value if value.tzinfo is None else value.astimezone(UTC)).isoformat()

    return str(value) if isinstance(value, UUID) else value


def _move_position(db: Session, old_content_id: UUID, new_content_id: UUID) -> Json | None:
    position = db.get(PlaybackPosition, old_content_id)

    if position is None or db.get(PlaybackPosition, new_content_id) is not None:
        return None

    saved = _values(position, POSITION_FIELDS)
    _change_key(db, position, PlaybackPosition.content_id, new_content_id)

    return saved


def _move_position_back(
    db: Session, old_content_id: UUID, new_content_id: UUID, saved: Mapping[str, Any]
) -> list[str]:
    """When the new file was watched since, it keeps its position and the old one gets its own again."""
    current = db.get(PlaybackPosition, new_content_id)
    was_watched_since = current is not None and _values(current, POSITION_FIELDS) != saved

    if db.get(PlaybackPosition, old_content_id) is None:
        if current is not None and not was_watched_since:
            _change_key(db, current, PlaybackPosition.content_id, old_content_id)
        else:
            dismissed_at = saved["dismissed_at"]
            db.add(
                PlaybackPosition(
                    content_id=old_content_id,
                    position_ms=saved["position_ms"],
                    duration_ms=saved["duration_ms"],
                    finished=saved["finished"],
                    dismissed_at=None if dismissed_at is None else datetime.fromisoformat(dismissed_at),
                    updated_at=datetime.fromisoformat(saved["updated_at"]),
                )
            )

    return ["playback position"] if was_watched_since else []


# ---------------------------------------------------------------- helpers


def _count(db: Session, table: type[Base], condition: ColumnElement[bool]) -> int:
    return db.scalar(select(func.count()).select_from(table).where(condition)) or 0


def _repoint(db: Session, table: Any, condition: ColumnElement[bool], values: Mapping[str, Any]) -> list[str]:
    key: InstrumentedAttribute[UUID] = table.id
    ids = list(db.scalars(select(key).where(condition)))

    if ids:
        _set(db, table, ids, values)

    return [str(row_id) for row_id in ids]


def _change_key(db: Session, row: Base, key: InstrumentedAttribute[UUID], value: UUID) -> None:
    """For a table with one row per file or content. The loaded object is of no use afterwards."""
    table = type(row)
    old_value = getattr(row, key.key)
    db.flush()
    db.expunge(row)
    db.execute(
        update(table)
        .where(key == old_value)
        # Keeps the time of watching: moving it is not watching.
        .values({key.key: value, **_keep_updated_at(table)})
        .execution_options(synchronize_session=False)
    )


def _keep_updated_at(table: Any) -> dict[str, Any]:
    return {"updated_at": table.updated_at} if hasattr(table, "updated_at") else {}


def _put_back(db: Session, table: Any, ids: list[str], values: Mapping[str, Any]) -> None:
    if ids:
        _set(db, table, [UUID(row_id) for row_id in ids], values)


def _set(db: Session, table: Any, ids: list[UUID], values: Mapping[str, Any]) -> None:
    db.execute(
        update(table)
        .where(table.id.in_(ids))
        .values({**values, **_keep_updated_at(table)})
        .execution_options(synchronize_session="fetch")
    )


def _text_id(recording: Recording | None) -> str | None:
    return None if recording is None else str(recording.id)
