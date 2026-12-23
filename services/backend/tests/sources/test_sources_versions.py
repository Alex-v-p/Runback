"""Owner data on the earlier version of a replaced file."""

from datetime import datetime

import pytest

from runback.core.errors import Conflict
from runback.documents.models import DocumentInfo
from runback.games.models import Game, GameRule, Recording, Rendition
from runback.library.models import Bookmark, Note, PlaybackPosition
from runback.media.models import MediaProbe
from runback.moments.models import Moment
from runback.sources import versions
from tests.sources.conftest import RUN_A, SESSION_2, Library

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

        library.write(SESSION_2, b"a re-encoded version")
        library.scan()
        self.new_id = library.content_of(SESSION_2).id

    def add_recording(self, content_id) -> Recording:
        recording = Recording(origin="suggested")
        self.library.db.add(recording)
        self.library.db.flush()
        self.library.db.add(Rendition(recording_id=recording.id, content_id=content_id))
        self.library.db.flush()

        return recording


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
    new_recording = marked.add_recording(marked.new_id)
    db.add(MediaProbe(content_id=marked.new_id, state="ok", duration_ms=60_000))
    db.flush()

    versions.carry_over(db, marked.entry_id, marked.old_id, ignore)
    db.expire_all()

    assert (marked.early.content_id, marked.early.recording_id) == (marked.new_id, new_recording.id)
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
