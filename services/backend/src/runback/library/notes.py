"""The owner's own words about a recording, a file or a folder."""

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.core import clock
from runback.core.errors import Conflict, InvalidRequest, NotFound
from runback.games.models import Rendition
from runback.library.history import record_change
from runback.library.inputs import RequiredNoteText
from runback.library.items import LibraryItem, load_items
from runback.library.locations import locate_contents
from runback.library.models import Note
from runback.library.timeline import (
    current_recording_id,
    load_recording_timeline,
    load_timelines,
)
from runback.sources.models import Entry


class NoteInput(BaseModel):
    """For a video give its `recording_id`, for any other file or a folder its `entry_id`."""

    model_config = ConfigDict(extra="forbid")

    recording_id: UUID | None = None
    content_id: UUID | None = Field(None, description="The version of the recording that is open.")
    entry_id: UUID | None = None
    body: RequiredNoteText

    @model_validator(mode="after")
    def _has_one_target(self) -> Self:
        if (self.recording_id is None) == (self.entry_id is None):
            raise ValueError("choose a recording or a file")

        if self.content_id is not None and self.recording_id is None:
            raise ValueError("a version needs a recording")

        return self


class NoteBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: RequiredNoteText


class LibraryNote(BaseModel):
    id: UUID
    body: str
    created_at: datetime
    updated_at: datetime
    recording_id: UUID | None
    content_id: UUID | None = Field(description="The version it was written with.")
    item: LibraryItem | None = Field(description="The file or folder, also when it is hidden or gone.")
    earlier_version: bool = Field(description="The file has other bytes now than when it was written.")


class NoteChange(BaseModel):
    note: LibraryNote
    event_id: UUID | None = Field(description="Give it to undo; null when nothing changed.")


class NoteRemoval(BaseModel):
    event_id: UUID


def add_note(db: Session, given: NoteInput) -> NoteChange:
    if given.recording_id is not None:
        note = _note_on_recording(db, given.recording_id, given.content_id, given.body)
    else:
        assert given.entry_id is not None
        entry = db.get(Entry, given.entry_id)

        if entry is None:
            raise NotFound("This file or folder is not in the library.")

        note = Note(entry_id=entry.id, content_id=entry.content_id, body=given.body)

    db.add(note)
    db.flush()

    return _recorded(db, note, "note.added", "Added a note", changes={"body": (None, note.body)})


def _note_on_recording(db: Session, recording_id: UUID, content_id: UUID | None, body: str) -> Note:
    recording_id = current_recording_id(db, recording_id)
    timeline = load_recording_timeline(db, recording_id)
    versions = [rendition.content_id for rendition in timeline.renditions]

    if content_id is not None and content_id not in versions:
        raise InvalidRequest("This version does not belong to the recording.", code="other_recording")

    # Kept with the bytes: when a confirmed pair is undone, the note stays with its own video.
    return Note(recording_id=recording_id, content_id=content_id or next(iter(versions), None), body=body)


def change_note(
    db: Session, note_id: UUID, body: str, *, corrects_event_id: UUID | None = None
) -> NoteChange:
    note = _live_note(db, note_id)

    if note.body == body:
        return NoteChange(note=_load_note(db, note), event_id=None)

    changes = {"body": (note.body, body)}
    note.body = body
    note.updated_at = clock.now()
    db.flush()

    return _recorded(db, note, "note.changed", "Changed a note", changes, corrects_event_id)


def remove_note(db: Session, note_id: UUID, *, corrects_event_id: UUID | None = None) -> NoteRemoval:
    note = _live_note(db, note_id)
    note.deleted_at = clock.now()
    db.flush()
    change = _recorded(
        db, note, "note.removed", "Removed a note", {"body": (note.body, None)}, corrects_event_id
    )
    assert change.event_id is not None

    return NoteRemoval(event_id=change.event_id)


def restore_note(db: Session, note_id: UUID, *, corrects_event_id: UUID | None = None) -> NoteChange:
    note = db.scalar(select(Note).where(Note.id == note_id).with_for_update())

    if note is None:
        raise NotFound("This note is not in the library.")

    if note.deleted_at is None:
        raise Conflict("This note is already back.", code="not_removed")

    note.deleted_at = None
    db.flush()

    changes = {"body": (None, note.body)}

    return _recorded(db, note, "note.restored", "Brought back a note", changes, corrects_event_id)


def list_notes(db: Session, *, recording_id: UUID | None, entry_id: UUID | None) -> list[LibraryNote]:
    """The notes on one thing, oldest first."""
    if (recording_id is None) == (entry_id is None):
        raise InvalidRequest("Choose a recording or a file.")

    statement = select(Note).where(Note.deleted_at.is_(None)).order_by(Note.created_at, Note.id)

    if recording_id is not None:
        contents = select(Rendition.content_id).where(
            Rendition.recording_id == current_recording_id(db, recording_id)
        )
        # The bytes decide where a note belongs; without them there is only the recording.
        by_content = Note.recording_id.is_not(None) & Note.content_id.in_(contents)
        by_recording = Note.content_id.is_(None) & (Note.recording_id == recording_id)
        statement = statement.where(by_content | by_recording)
    else:
        statement = statement.where(Note.entry_id == entry_id)

    return load_notes(db, db.scalars(statement).all())


def load_notes(db: Session, notes: Sequence[Note]) -> list[LibraryNote]:
    contents = {note.content_id for note in notes if note.content_id and note.entry_id is None}
    locations = locate_contents(db, contents)
    timelines = load_timelines(db, contents)
    entry_ids = {location.entry_id for location in locations.values()}
    entry_ids |= {note.entry_id for note in notes if note.entry_id}
    items = {item.id: item for item in load_items(db, list(entry_ids))}
    result = []

    for note in notes:
        location = locations.get(note.content_id) if note.content_id else None
        timeline = timelines.get(note.content_id) if note.content_id else None
        entry_id = note.entry_id or (location.entry_id if location else None)
        item = items.get(entry_id) if entry_id else None
        earlier_version = (
            item is not None and note.content_id is not None and item.content_id != note.content_id
        )
        result.append(
            LibraryNote(
                id=note.id,
                body=note.body,
                created_at=note.created_at,
                updated_at=note.updated_at,
                recording_id=timeline.recording_id if timeline else note.recording_id,
                content_id=note.content_id,
                item=item,
                earlier_version=earlier_version,
            )
        )

    return result


def _load_note(db: Session, note: Note) -> LibraryNote:
    return load_notes(db, [note])[0]


def _live_note(db: Session, note_id: UUID) -> Note:
    note = db.scalar(select(Note).where(Note.id == note_id, Note.deleted_at.is_(None)).with_for_update())

    if note is None:
        raise NotFound("This note is not in the library.")

    return note


def _recorded(
    db: Session,
    note: Note,
    action: str,
    summary: str,
    changes: dict[str, Any],
    corrects_event_id: UUID | None = None,
) -> NoteChange:
    loaded = _load_note(db, note)
    name = loaded.item.name if loaded.item else None
    event = record_change(
        db,
        action,
        target_type="note",
        target_id=note.id,
        target_label=name,
        summary=f"{summary} on {name}" if name else summary,
        changes=changes,
        corrects_event_id=corrects_event_id,
    )

    return NoteChange(note=loaded, event_id=event.id)
