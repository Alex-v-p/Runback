"""Owner data on the earlier version of a replaced file."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import pytest

from runback.core.errors import Conflict
from runback.documents.models import DocumentInfo
from runback.games.models import Game, GameRule, Recording, Rendition
from runback.library.inputs import NOTE_LENGTH
from runback.library.models import Bookmark, Note, PlaybackPosition
from runback.media.models import MediaProbe
from runback.moments.models import Moment
from runback.sources import versions
from tests.sources.conftest import RUN_A, SESSION_2, SESSION_10, Library

NOTES_PDF = "Recordings/2025/Terraria/Run B/Notes/Field notes.pdf"


def ignore(*_arguments: object) -> None:
    """Nothing listens in these tests."""


class Marked:
    """A video with owner data on it that was then replaced."""

    def __init__(self, library: Library) -> None:
        db = library.db
        self.library = library
        self.entry_id = library.entry_id(SESSION_2)
        self.old_id = library.content_of(SESSION_2).id
        self.old_recording = self.add_recording(self.old_id)
        self.old_recording.title = "The first night"
        self.old_recording.recorded_local = datetime(2024, 3, 14, 20, 15)
        self.old_recording.recorded_precision = "minute"
        self.old_recording.recorded_origin = "owner"

        game = Game(title="Terraria", title_key="terraria", origin="owner")
        db.add(game)
        db.flush()

        self.early = Moment(
            recording_id=self.old_recording.id, content_id=self.old_id, start_ms=1000, origin="owner"
        )
        self.late = Moment(
            recording_id=self.old_recording.id, content_id=self.old_id, start_ms=90_000, origin="owner"
        )
        self.suggested = Moment(
            recording_id=self.old_recording.id, content_id=self.old_id, start_ms=1500, origin="suggested"
        )
        self.note = Note(recording_id=self.old_recording.id, body="Found the cave")
        self.rule = GameRule(scope="recording", recording_id=self.old_recording.id, game_id=game.id)
        db.add_all([self.early, self.late, self.suggested, self.note, self.rule])
        db.add(PlaybackPosition(content_id=self.old_id, position_ms=5000))
        db.flush()

        self.old_bytes = library.path(SESSION_2).read_bytes()
        library.write(SESSION_2, b"a re-encoded version")
        library.scan()
        self.new_id = library.content_of(SESSION_2).id

    def restore_file(self) -> None:
        self.library.write(SESSION_2, self.old_bytes, age=1800)
        self.library.scan()

    def add_recording(self, content_id) -> Recording:
        recording = Recording(origin="suggested")
        self.library.db.add(recording)
        self.library.db.flush()
        self.library.db.add(Rendition(recording_id=recording.id, content_id=content_id))
        self.library.db.flush()

        return recording


def moved_groups(marked: Marked) -> list[str]:
    fields = marked.library.changes(versions.CARRIED_OVER)["moved"]["fields"]

    return [group["group"] for group in fields]


@pytest.fixture
def marked(library: Library) -> Marked:
    return Marked(library)


def test_owner_data_stays_on_the_earlier_version_and_is_reported(marked: Marked):
    db = marked.library.db

    assert marked.early.content_id == marked.old_id
    [changed] = versions.changed_files(db)
    assert changed.entry.id == marked.entry_id
    now, before = changed.versions
    assert (now.content.id, before.content.id) == (marked.new_id, marked.old_id)
    assert not now.owner_data
    data = before.owner_data
    assert (data.bookmarks, data.notes, data.has_position, data.corrections) == (2, 1, True, 3)


def test_carrying_over_waits_for_the_recording_of_the_new_file(marked: Marked):
    with pytest.raises(Conflict) as failure:
        versions.carry_over(marked.library.db, marked.entry_id, marked.old_id, ignore)

    assert failure.value.code == "file_not_ready"


def test_owner_data_is_carried_over_when_asked_and_can_go_back(marked: Marked):
    db = marked.library.db
    old_recording = marked.old_recording
    new_recording = marked.add_recording(marked.new_id)
    db.add(MediaProbe(content_id=marked.new_id, state="ok", duration_ms=60_000))
    db.flush()

    versions.carry_over(db, marked.entry_id, marked.old_id, ignore)
    db.expire_all()

    assert (marked.early.content_id, marked.early.recording_id) == (marked.new_id, new_recording.id)
    assert moved_groups(marked) == ["title", "date"]
    # After the end of the new video, and a suggestion about the old one.
    assert marked.late.content_id == marked.suggested.content_id == marked.old_id
    assert marked.note.recording_id == marked.rule.recording_id == new_recording.id
    assert (new_recording.title, new_recording.recorded_origin) == ("The first night", "owner")
    assert db.get_one(PlaybackPosition, marked.new_id).position_ms == 5000

    versions.undo_carry_over(db, marked.entry_id, ignore)
    db.expire_all()

    assert (marked.early.content_id, marked.early.recording_id) == (marked.old_id, marked.old_recording.id)
    assert marked.note.recording_id == marked.rule.recording_id == marked.old_recording.id
    assert (new_recording.title, new_recording.recorded_origin) == (None, None)
    assert (old_recording.title, old_recording.recorded_precision) == ("The first night", "minute")
    assert db.get_one(PlaybackPosition, marked.old_id).position_ms == 5000
    assert db.get(PlaybackPosition, marked.new_id) is None

    with pytest.raises(Conflict):
        versions.undo_carry_over(db, marked.entry_id, ignore)


def test_marks_stay_with_a_copy_that_still_has_the_earlier_version(library: Library):
    entry_id, content_id = library.entry_id(SESSION_2), library.content_of(SESSION_2).id
    library.copy(SESSION_2, f"{RUN_A}/Copy.mp4")
    library.scan()
    library.write(SESSION_2, b"another recording")
    library.scan()

    with pytest.raises(Conflict) as failure:
        versions.carry_over(library.db, entry_id, content_id, ignore)

    assert failure.value.code == "earlier_version_in_use"


def test_page_bookmarks_follow_only_to_pages_that_exist(library: Library):
    db = library.db
    entry = library.entry(NOTES_PDF)
    pages = [Bookmark(entry_id=entry.id, content_id=entry.content_id, page_number=page) for page in (1, 2)]
    db.add_all(pages)
    db.flush()
    old_content_id = library.content_of(NOTES_PDF).id

    library.write(NOTES_PDF, b"%PDF-1.4 a shorter version")
    library.scan()
    new_content_id = library.content_of(NOTES_PDF).id
    db.add(DocumentInfo(content_id=new_content_id, state="ok", page_count=1))
    db.flush()

    versions.carry_over(db, entry.id, old_content_id, ignore)
    db.expire_all()

    assert [page.content_id for page in pages] == [new_content_id, old_content_id]
    # The second page has no place in the new file, so the owner still gets to see it.
    [changed] = versions.changed_files(db)
    assert [version.owner_data.bookmarks for version in changed.versions] == [1, 1]


def test_a_page_marked_again_in_the_new_version_is_not_left_behind(library: Library):
    db = library.db
    entry = library.entry(NOTES_PDF)
    old_content_id = library.content_of(NOTES_PDF).id
    old_page = Bookmark(entry_id=entry.id, content_id=old_content_id, page_number=3)
    db.add(old_page)
    db.flush()

    library.write(NOTES_PDF, b"%PDF-1.4 another version")
    library.scan()
    new_content_id = library.content_of(NOTES_PDF).id
    assert [file.entry.id for file in versions.changed_files(db)] == [entry.id]

    db.add(Bookmark(entry_id=entry.id, content_id=new_content_id, page_number=3))
    db.flush()
    assert versions.changed_files(db) == []

    versions.carry_over(db, entry.id, old_content_id, ignore)
    db.expire_all()

    assert old_page.content_id == old_content_id
    assert versions.changed_files(db) == []


@dataclass
class TwiceMarked:
    """A page that is marked in the earlier and in the current version of a PDF."""

    entry_id: UUID
    old_content_id: UUID
    old_page: Bookmark
    new_page: Bookmark


def mark_page_in_both_versions(library: Library, earlier: dict, newer: dict) -> TwiceMarked:
    entry = library.entry(NOTES_PDF)
    old_content_id = library.content_of(NOTES_PDF).id
    old_page = Bookmark(entry_id=entry.id, content_id=old_content_id, page_number=3, **earlier)
    library.db.add(old_page)
    library.db.flush()

    library.write(NOTES_PDF, b"%PDF-1.4 another version")
    library.scan()
    new_content_id = library.content_of(NOTES_PDF).id
    new_page = Bookmark(entry_id=entry.id, content_id=new_content_id, page_number=3, **newer)
    library.db.add(new_page)
    library.db.flush()

    return TwiceMarked(entry.id, old_content_id, old_page, new_page)


def test_a_note_on_a_page_that_was_marked_again_is_not_lost_from_sight(library: Library):
    db = library.db
    marked = mark_page_in_both_versions(
        library,
        {"title": "The map", "note": "The cave is behind the waterfall"},
        {"title": "Map", "note": "Better scan"},
    )
    [changed] = versions.changed_files(db)
    assert [version.owner_data.bookmarks for version in changed.versions] == [1, 1]

    versions.carry_over(db, marked.entry_id, marked.old_content_id, ignore)
    db.expire_all()

    assert marked.new_page.title == "Map"
    assert marked.new_page.note == "Better scan\n\nThe map\n\nThe cave is behind the waterfall"
    assert marked.old_page.note == "The cave is behind the waterfall"
    assert versions.changed_files(db) == []

    versions.undo_carry_over(db, marked.entry_id, ignore)
    db.expire_all()

    assert (marked.new_page.title, marked.new_page.note) == ("Map", "Better scan")
    assert len(versions.changed_files(db)) == 1


def test_undoing_keeps_a_page_note_that_was_changed_since(library: Library):
    db = library.db
    marked = mark_page_in_both_versions(library, {"note": "Behind the waterfall"}, {})
    versions.carry_over(db, marked.entry_id, marked.old_content_id, ignore)
    db.expire_all()
    marked.new_page.note = "Behind the second waterfall"
    db.flush()

    versions.undo_carry_over(db, marked.entry_id, ignore)
    db.expire_all()

    assert marked.new_page.note == "Behind the second waterfall"
    kept = library.changes(versions.CARRY_OVER_UNDONE)["kept_on_new_version"]
    assert kept == ["page bookmarks"]


def test_a_page_note_that_does_not_fit_stays_listed(library: Library):
    db = library.db
    marked = mark_page_in_both_versions(library, {"note": "a" * NOTE_LENGTH}, {"note": "Better scan"})

    versions.carry_over(db, marked.entry_id, marked.old_content_id, ignore)
    db.expire_all()

    assert marked.new_page.note == "Better scan"
    assert len(versions.changed_files(db)) == 1


# ---------------------------------------------------------------- what is really left behind


def test_nothing_is_left_behind_after_everything_was_carried_over(marked: Marked):
    db = marked.library.db
    marked.add_recording(marked.new_id)

    versions.carry_over(db, marked.entry_id, marked.old_id, ignore)

    assert versions.changed_files(db) == []


def test_values_set_again_for_the_new_version_are_not_left_behind(marked: Marked):
    db = marked.library.db
    new_recording = marked.add_recording(marked.new_id)
    new_recording.title = "The first night, better sound"
    db.add(PlaybackPosition(content_id=marked.new_id, position_ms=9000))
    db.flush()

    versions.carry_over(db, marked.entry_id, marked.old_id, ignore)
    db.expire_all()

    assert new_recording.title == "The first night, better sound"
    assert marked.old_recording.title == "The first night"
    assert versions.changed_files(db) == []


def test_a_file_that_was_put_back_is_not_a_changed_file(marked: Marked):
    library = marked.library
    marked.restore_file()

    assert library.content_of(SESSION_2).id == marked.old_id
    assert versions.changed_files(library.db) == []
    listed = [version.content.id for version in versions.versions_of(library.db, marked.entry_id)]
    assert listed == [marked.old_id, marked.new_id]


def test_a_file_that_is_being_written_is_not_a_changed_file_yet(marked: Marked):
    library = marked.library
    library.write(SESSION_2, b"half of a third version", age=0)
    library.scan()

    assert versions.changed_files(library.db) == []


# ---------------------------------------------------------------- a recording with another copy


def add_copy(marked: Marked) -> None:
    """The owner accepted before that another file shows the same recording."""
    other = marked.library.content_of(SESSION_10)
    marked.library.db.add(
        Rendition(recording_id=marked.old_recording.id, content_id=other.id, link_state="accepted")
    )
    marked.library.db.flush()


def test_what_belongs_to_the_recording_stays_with_its_other_copy(marked: Marked):
    db = marked.library.db
    add_copy(marked)
    on_file = Note(recording_id=marked.old_recording.id, content_id=marked.old_id, body="Bad sound here")
    db.add(on_file)
    new_recording = marked.add_recording(marked.new_id)

    versions.carry_over(db, marked.entry_id, marked.old_id, ignore)
    db.expire_all()

    assert marked.note.recording_id == marked.rule.recording_id == marked.old_recording.id
    assert (marked.old_recording.title, new_recording.title) == ("The first night", None)
    assert (marked.early.content_id, marked.early.recording_id) == (marked.new_id, new_recording.id)
    assert (on_file.content_id, on_file.recording_id) == (marked.new_id, new_recording.id)
    # Title, date, game correction and note.
    assert marked.library.changes(versions.CARRIED_OVER)["stayed_on_recording"] == 4
    assert versions.changed_files(db) == []

    versions.undo_carry_over(db, marked.entry_id, ignore)
    db.expire_all()

    assert (marked.early.content_id, marked.early.recording_id) == (marked.old_id, marked.old_recording.id)
    assert (on_file.content_id, on_file.recording_id) == (marked.old_id, marked.old_recording.id)


def test_a_copy_that_is_gone_does_not_keep_the_corrections(marked: Marked):
    db = marked.library.db
    add_copy(marked)
    marked.library.delete(SESSION_10)
    marked.library.scan()
    new_recording = marked.add_recording(marked.new_id)

    versions.carry_over(db, marked.entry_id, marked.old_id, ignore)
    db.expire_all()

    assert marked.rule.recording_id == marked.note.recording_id == new_recording.id


# ---------------------------------------------------------------- undoing after newer changes


def test_undoing_keeps_what_the_owner_changed_since(marked: Marked):
    db = marked.library.db
    new_recording = marked.add_recording(marked.new_id)
    versions.carry_over(db, marked.entry_id, marked.old_id, ignore)
    db.expire_all()
    new_recording.title = "Night one, fixed audio"
    db.get_one(PlaybackPosition, marked.new_id).position_ms = 42_000
    db.flush()

    versions.undo_carry_over(db, marked.entry_id, ignore)
    db.expire_all()

    assert new_recording.title == "Night one, fixed audio"
    assert db.get_one(PlaybackPosition, marked.new_id).position_ms == 42_000
    # The date was not touched since, so it goes back.
    assert new_recording.recorded_local is None
    assert marked.old_recording.recorded_local == datetime(2024, 3, 14, 20, 15)
    assert marked.old_recording.title == "The first night"
    assert db.get_one(PlaybackPosition, marked.old_id).position_ms == 5000
    kept = marked.library.changes(versions.CARRY_OVER_UNDONE)["kept_on_new_version"]
    assert kept == ["title", "playback position"]
