"""Possible moves and duplicates: suggesting them, and what the owner's answer does."""

from uuid import UUID

import pytest
from sqlalchemy import select

from runback.core.errors import Conflict
from runback.games.models import GameRule, Recording, Rendition
from runback.library.models import Bookmark, Note, PlaybackPosition
from runback.moments.models import Moment
from runback.sources import matches
from runback.sources.comparison import request_comparison
from runback.sources.models import Entry
from tests.sources.conftest import LOOKOUT, MOBILE, RECORDINGS, RUN_A, SESSION_2, SESSION_10, Library

YEAR = "Recordings/2024"
RENAMED_YEAR = "Recordings/2024 old"
FILES = (SESSION_2, SESSION_10, MOBILE, LOOKOUT)


def ignore(*_arguments: object) -> None:
    """Nothing listens in these tests."""


def add_recording(library: Library, content_id: UUID) -> Recording:
    recording = Recording(origin="suggested")
    library.db.add(recording)
    library.db.flush()
    library.db.add(Rendition(recording_id=recording.id, content_id=content_id))
    library.db.flush()

    return recording


def test_a_renamed_year_can_be_joined_as_one_folder(either_library: Library):
    library = either_library
    ids = {path: library.entry_id(path) for path in (*FILES, YEAR, RUN_A, f"{YEAR}/Hades")}
    contents = {path: library.content_of(path).id for path in FILES}
    folders = library.count("directory")
    library.move(YEAR, RENAMED_YEAR)

    library.scan()

    assert library.dataset(YEAR).health == "offline"
    assert library.entry_id(SESSION_2) == ids[SESSION_2]
    [group] = matches.by_folder(library.db)
    assert (group.folder_path, group.other_folder_path) == ("2024", "2024 old")
    assert (group.folder_id, len(group.match_ids)) == (ids[YEAR], 4)

    matches.decide(library.db, group.match_ids, "accepted", ignore)

    for path, entry_id in ids.items():
        assert library.entry_id(path.replace(YEAR, RENAMED_YEAR)) == entry_id

    for path, content_id in contents.items():
        assert library.content_of(path.replace(YEAR, RENAMED_YEAR)).id == content_id

    before = library.snapshot()
    result = library.scan()
    assert (result["added"], result["moved"], result["missing"]) == (0, 0, 0)
    assert library.snapshot() == before
    assert (library.count(), library.count("directory")) == (11, folders)
    assert library.matches("possible_move") == []

    # The old year has nothing left, so it no longer keeps the share from being scanned completely.
    library.scan()
    scanned_at = library.source(RECORDINGS).last_complete_scan_at
    assert scanned_at == library.last_complete_scan(RECORDINGS)


def test_joining_a_folder_can_be_undone(library: Library):
    before = {path: library.entry_id(path) for path in (*FILES, YEAR, RUN_A)}
    library.move(YEAR, RENAMED_YEAR)
    library.scan()
    snapshot = library.snapshot()
    [group] = matches.by_folder(library.db)

    matches.decide(library.db, group.match_ids, "accepted", ignore)
    matches.undo_decision(library.db, group.match_ids, ignore)

    library.db.expire_all()
    assert library.snapshot() == snapshot
    assert {path: library.entry_id(path) for path in before} == before


def test_accepting_a_move_brings_back_everything_the_owner_made(big_library: Library):
    library = big_library
    entry_id, content_id = library.entry_id(SESSION_2), library.content_of(SESSION_2).id
    recording = add_recording(library, content_id)
    new_path = f"{RUN_A}/Session 3.mp4"
    library.move(SESSION_2, new_path)
    library.set_age(new_path, 7200)
    library.scan()

    # Used as if it were another recording, before the owner saw the suggestion.
    found = library.entry(new_path)
    found_recording = add_recording(library, library.content_of(new_path).id)
    bookmark = library.bookmark(new_path)
    moment = Moment(
        recording_id=found_recording.id, content_id=found.content_id, start_ms=5000, origin="owner"
    )
    library.db.add_all([moment, PlaybackPosition(content_id=found.content_id, position_ms=7000)])
    library.db.flush()
    [match] = library.matches("possible_move")

    matches.decide(library.db, [match.id], "accepted", ignore)
    library.db.expire_all()

    restored = library.entry(new_path)
    assert (restored.id, restored.content_id) == (entry_id, content_id)
    assert bookmark.entry_id == entry_id
    assert (moment.content_id, moment.recording_id) == (content_id, recording.id)
    assert found_recording.merged_into_id == recording.id
    assert library.db.get_one(PlaybackPosition, content_id).position_ms == 7000

    matches.undo_decision(library.db, [match.id], ignore)
    library.db.expire_all()

    assert library.entry_id(new_path) == found.id
    assert library.db.get_one(Entry, entry_id).presence == "missing"
    assert (bookmark.entry_id, moment.content_id) == (found.id, found.content_id)
    assert moment.recording_id == found_recording.id
    assert library.db.get_one(Recording, found_recording.id).merged_into_id is None


def test_undoing_a_move_keeps_a_title_the_owner_changed_since(big_library: Library):
    library = big_library
    recording = add_recording(library, library.content_of(SESSION_2).id)
    new_path = f"{RUN_A}/Session 3.mp4"
    library.move(SESSION_2, new_path)
    library.set_age(new_path, 7200)
    library.scan()
    found_recording = add_recording(library, library.content_of(new_path).id)
    found_recording.title = "The cave"
    library.db.flush()
    [match] = library.matches("possible_move")
    matches.decide(library.db, [match.id], "accepted", ignore)
    library.db.expire_all()
    assert recording.title == "The cave"
    recording.title = "The deep cave"
    library.db.flush()

    matches.undo_decision(library.db, [match.id], ignore)
    library.db.expire_all()

    assert (recording.title, found_recording.title) == ("The deep cave", "The cave")


def test_a_game_correction_follows_its_file_to_the_earlier_bytes(big_library: Library):
    library = big_library
    entry_id, content_id = library.entry_id(SESSION_2), library.content_of(SESSION_2).id
    new_path = f"{RUN_A}/Session 3.mp4"
    library.move(SESSION_2, new_path)
    library.set_age(new_path, 7200)
    library.scan()
    found = library.entry(new_path)
    found_id, found_content_id = found.id, found.content_id
    rule = GameRule(scope="entry", entry_id=found_id, content_id=found_content_id, game_id=None)
    library.db.add(rule)
    library.db.flush()
    [match] = library.matches("possible_move")

    matches.decide(library.db, [match.id], "accepted", ignore)
    library.db.expire_all()
    assert (rule.entry_id, rule.content_id) == (entry_id, content_id)

    matches.undo_decision(library.db, [match.id], ignore)
    library.db.expire_all()
    assert (rule.entry_id, rule.content_id) == (found_id, found_content_id)


def test_a_file_with_confirmed_copies_is_not_joined_to_an_earlier_one(big_library: Library):
    """Its recording would be merged away while the copies still show it."""
    library = big_library
    add_recording(library, library.content_of(SESSION_2).id)
    new_path = f"{RUN_A}/Session 3.mp4"
    library.move(SESSION_2, new_path)
    library.set_age(new_path, 7200)
    library.scan()
    found_recording = add_recording(library, library.content_of(new_path).id)
    library.db.add(Rendition(recording_id=found_recording.id, content_id=library.content_of(MOBILE).id))
    library.db.flush()
    [match] = library.matches("possible_move")

    with pytest.raises(Conflict) as refusal:
        matches.decide(library.db, [match.id], "accepted", ignore)

    assert refusal.value.code == "found_file_has_versions"


def test_a_rejected_move_is_not_suggested_again(library: Library):
    library.copy(SESSION_2, f"{RUN_A}/One.mp4")
    library.move(SESSION_2, f"{RUN_A}/Two.mp4")
    library.scan()
    match_ids = [match.id for match in library.matches("possible_move")]

    with pytest.raises(Conflict):
        matches.decide(library.db, match_ids, "accepted", ignore)

    matches.decide(library.db, match_ids, "rejected", ignore)
    library.scan()

    assert library.matches("possible_move") == []
    assert len(library.matches("possible_move", "rejected")) == 2


def test_a_suggestion_disappears_when_the_old_folder_is_back(library: Library):
    library.move(YEAR, "aside")
    library.copy("aside/Terraria/Run A/Session 2.mp4", "Recordings/2025/Copy.mp4")
    library.scan()
    assert len(library.matches("possible_move")) == 1

    library.move("aside", YEAR)
    library.scan()

    assert library.matches("possible_move") == []
    assert library.count() == 12


@pytest.mark.parametrize(("is_same", "state"), [(True, "accepted"), (False, "rejected")])
def test_a_full_comparison_settles_a_possible_duplicate(big_library: Library, is_same: bool, state: str):
    library = big_library
    data = bytearray(b"x" * 100_000)
    library.write(f"{RUN_A}/One.mp4", bytes(data))
    data[1000] = ord("x" if is_same else "y")
    library.write(f"{RUN_A}/Other.mp4", bytes(data))
    library.scan()
    [match] = library.matches("possible_duplicate")

    request_comparison(library.db, match.id)
    library.work()

    [decided] = library.matches("possible_duplicate", state)
    assert decided.id == match.id
    hashes = {library.content_of(f"{RUN_A}/{name}.mp4").sha256 for name in ("One", "Other")}
    assert len(hashes) == (1 if is_same else 2) and None not in hashes


def test_notes_follow_their_file_when_a_move_is_recognised_late(library: Library):
    """The two sources are scanned one after the other, so the file has a second record for a while."""
    path = "Recordings-Archive/2023/Minecraft/Session 2.mp4"
    entry_id = library.entry_id(path)
    library.move(path, "Recordings/2025/Minecraft.mp4")
    library.scan("Recordings")

    found_id = library.entry_id("Recordings/2025/Minecraft.mp4")
    note = Note(entry_id=found_id, body="Seen after the move")
    library.db.add_all([note, Bookmark(entry_id=found_id)])
    library.scan()

    assert library.entry_id("Recordings/2025/Minecraft.mp4") == entry_id
    assert library.db.get_one(Note, note.id).entry_id == entry_id
    assert library.db.get_one(Entry, found_id).joined_into_id == entry_id
    assert library.db.scalars(select(Bookmark.entry_id)).all() == [entry_id]
