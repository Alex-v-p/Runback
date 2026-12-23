"""Moves, renames, replaced files and repeat scans, on a changing copy of the demo shares."""

import os
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select, update

from runback.core import clock
from runback.jobs.contracts import JobCancelled
from runback.jobs.models import Job
from runback.sources import scan
from runback.sources.fingerprints import take_fingerprint
from runback.sources.models import Content, Dataset, Entry, EntryContent, ScanRun
from runback.sources.scan import ScanRequest, request_scan
from runback.sources.settings import ScanSettings, save_scan_settings
from tests.sources.conftest import (
    ARCHIVE,
    LOOKOUT,
    MOBILE,
    RECORDINGS,
    RECOVERED,
    RUN_A,
    SESSION_2,
    SESSION_10,
    Library,
)

# ---------------------------------------------------------------- the first scan


def test_the_first_scan_finds_the_whole_demo_library(shares: Library):
    result = shares.scan()

    assert (result["directories"], result["files"], result["added"]) == (90, 11, 11)
    assert (shares.count("directory"), shares.count("file")) == (90, 11)
    assert shares.db.scalar(select(func.sum(Entry.size_bytes)).where(Entry.kind == "file")) == 1_692_943

    files_by_dataset = {
        (source.root_path, dataset.relative_path): shares.run(
            f"{source.root_path}/{dataset.relative_path}".rstrip("/")
        ).seen_files
        for source in (shares.source(RECORDINGS), shares.source(ARCHIVE))
        for dataset in shares.db.scalars(select(Dataset).where(Dataset.source_id == source.id))
    }
    assert files_by_dataset == {
        (RECORDINGS, ""): 0,
        (RECORDINGS, "2024"): 4,
        (RECORDINGS, "2025"): 4,
        (RECORDINGS, "2026"): 0,
        (ARCHIVE, ""): 1,
        (ARCHIVE, "2019"): 0,
        (ARCHIVE, "2020"): 1,
        (ARCHIVE, "2021"): 0,
        (ARCHIVE, "2022"): 0,
        (ARCHIVE, "2023"): 1,
    }


def test_every_finished_file_is_announced_with_its_kind(shares: Library):
    shares.scan()

    kinds = [shares.db.get_one(Content, content_id).media_kind for content_id, _ in shares.ready]
    assert sorted(kinds) == ["image"] * 3 + ["other"] + ["pdf"] + ["video"] * 6


def test_entries_form_a_tree_with_the_exact_names(library: Library):
    entry = library.entry(MOBILE)
    names = []

    while entry.parent_id is not None:
        names.append(entry.name)
        entry = library.db.get_one(Entry, entry.parent_id)

    assert names == ["Session 10.mp4", "Mobile", "Run A", "Terraria", "2024"]
    assert (entry.relative_path, entry.depth, entry.name) == ("", 0, "Recordings")


def test_a_year_that_never_had_files_is_healthy(library: Library):
    assert library.dataset("Recordings/2026").health == "healthy"
    assert library.source(RECORDINGS).health == "healthy"


def test_a_repeat_scan_adds_nothing_and_reads_nothing(library: Library, monkeypatch):
    before = library.snapshot()
    events = library.count_events()
    scanned_at = library.last_complete_scan("Recordings/2024")

    def refuse(*_arguments):
        raise AssertionError("an unchanged file was read")

    monkeypatch.setattr("runback.sources.observe.take_fingerprint", refuse)
    result = library.scan()

    assert result["files"] == 11
    assert library.snapshot() == before
    assert library.count_events() == events
    assert library.ready == []
    assert library.last_complete_scan("Recordings/2024") > scanned_at


def test_a_touched_file_is_the_same_file(library: Library):
    before = library.snapshot()
    library.set_age(SESSION_2, 10)

    result = library.scan()

    assert library.snapshot() == before
    assert (result["changed"], result["growing"]) == (0, 0)
    assert library.entry(SESSION_2).stability == "stable"


# ---------------------------------------------------------------- moves


def test_a_renamed_file_keeps_its_entry_and_content(library: Library):
    entry_id, content_id = library.entry_id(SESSION_2), library.content_of(SESSION_2).id
    library.move(SESSION_2, f"{RUN_A}/Session 3.mp4")

    result = library.scan()

    moved = library.entry(f"{RUN_A}/Session 3.mp4")
    assert (moved.id, moved.content_id, moved.name) == (entry_id, content_id, "Session 3.mp4")
    assert (result["moved"], result["added"], result["missing"]) == (1, 0, 0)
    assert library.count() == 11
    assert library.ready == [(content_id, entry_id)]

    [event] = library.events("file.moved")
    assert event.target_id == str(entry_id)
    assert library.changes("file.moved")["recognised_by"] == "all bytes"


def test_a_renamed_folder_keeps_its_identity_with_everything_in_it(library: Library):
    inside = {path: library.entry_id(path) for path in (SESSION_2, SESSION_10, MOBILE, LOOKOUT)}
    folders = {path: library.entry_id(path) for path in (RUN_A, f"{RUN_A}/Mobile", f"{RUN_A}/Images")}
    library.move(RUN_A, "Recordings/2024/Terraria/Run Alpha")

    library.scan()

    for path, entry_id in {**inside, **folders}.items():
        assert library.entry_id(path.replace("Run A", "Run Alpha")) == entry_id

    assert library.entry("Recordings/2024/Terraria/Run Alpha/Session 2.mp4").parent_id == folders[RUN_A]
    assert (library.count(), library.count("directory")) == (11, 90)


def test_a_split_folder_is_not_guessed_to_be_one_of_the_parts(library: Library):
    folder_id = library.entry_id(RUN_A)
    files = {path: library.entry_id(path) for path in (SESSION_2, SESSION_10)}
    library.move(SESSION_2, "Recordings/2024/Terraria/Part 1/Session 2.mp4")
    library.move(SESSION_10, "Recordings/2024/Terraria/Part 2/Session 10.mp4")
    library.move(LOOKOUT, "Recordings/2024/Terraria/Part 1/Lookout.png")
    library.move(MOBILE, "Recordings/2024/Terraria/Part 2/Mobile.mp4")
    library.delete(RUN_A)

    library.scan()

    assert library.entry_id("Recordings/2024/Terraria/Part 1/Session 2.mp4") == files[SESSION_2]
    assert library.entry_id("Recordings/2024/Terraria/Part 2/Session 10.mp4") == files[SESSION_10]
    assert [folder.id for folder in library.find(RUN_A, "missing")] == [folder_id]


def test_an_empty_folder_that_was_renamed_is_a_new_folder(library: Library):
    folder_id = library.entry_id("Recordings/2024/Hades")
    library.move("Recordings/2024/Hades", "Recordings/2024/Hades II")

    library.scan()

    assert library.entry_id("Recordings/2024/Hades II") != folder_id
    assert library.db.get_one(Entry, folder_id).presence == "missing"


@pytest.mark.parametrize("fixture", ["library", "big_library"])
def test_swapped_files_keep_their_own_identity(fixture: str, request: pytest.FixtureRequest):
    library: Library = request.getfixturevalue(fixture)
    first, second = library.entry_id(SESSION_2), library.entry_id(SESSION_10)
    contents = library.content_of(SESSION_2).id, library.content_of(SESSION_10).id
    library.swap(SESSION_2, SESSION_10)

    result = library.scan()

    assert (library.entry_id(SESSION_10), library.entry_id(SESSION_2)) == (first, second)
    assert (library.content_of(SESSION_10).id, library.content_of(SESSION_2).id) == contents
    assert (result["moved"], result["changed"], result["missing"]) == (2, 0, 0)
    assert library.count() == 11


def test_swapped_files_with_the_same_size_and_time_are_noticed(library: Library):
    first = library.write(f"{RUN_A}/a.mp4", b"a" * 100)
    second = library.write(f"{RUN_A}/b.mp4", b"b" * 100)
    library.scan()
    moment = first.stat().st_mtime
    ids = library.entry_id(f"{RUN_A}/a.mp4"), library.entry_id(f"{RUN_A}/b.mp4")

    os.utime(second, (moment, moment))
    library.scan()
    library.swap(f"{RUN_A}/a.mp4", f"{RUN_A}/b.mp4")
    library.scan()

    assert (library.entry_id(f"{RUN_A}/b.mp4"), library.entry_id(f"{RUN_A}/a.mp4")) == ids


def test_a_chain_of_renames_is_followed(library: Library):
    second, tenth = library.entry_id(SESSION_2), library.entry_id(SESSION_10)
    library.move(SESSION_10, f"{RUN_A}/Session 11.mp4")
    library.move(SESSION_2, SESSION_10)

    result = library.scan()

    assert library.entry_id(f"{RUN_A}/Session 11.mp4") == tenth
    assert library.entry_id(SESSION_10) == second
    assert (result["moved"], result["missing"], result["changed"], library.count()) == (2, 0, 0, 11)


def test_a_file_can_move_to_another_source(library: Library):
    entry_id = library.entry_id(f"{ARCHIVE}/{RECOVERED}")
    library.move(f"{ARCHIVE}/{RECOVERED}", f"Recordings/2025/Terraria/{RECOVERED}")

    library.scan()

    moved = library.entry(f"Recordings/2025/Terraria/{RECOVERED}")
    assert (moved.id, moved.source_id) == (entry_id, library.source(RECORDINGS).id)
    assert moved.dataset_id == library.dataset("Recordings/2025").id
    assert library.dataset(ARCHIVE).health == "healthy"
    assert library.count() == 11


@pytest.mark.parametrize("order", [(RECORDINGS, ARCHIVE), (ARCHIVE, RECORDINGS)])
def test_a_move_between_sources_scanned_one_by_one_ends_the_same(library: Library, order):
    entry_id = library.entry_id(f"{ARCHIVE}/{RECOVERED}")
    bookmark = library.bookmark(f"{ARCHIVE}/{RECOVERED}")
    library.move(f"{ARCHIVE}/{RECOVERED}", f"Recordings/2025/Terraria/{RECOVERED}")

    for source in order:
        library.scan(source)

    library.scan()

    assert library.entry_id(f"Recordings/2025/Terraria/{RECOVERED}") == entry_id
    assert library.db.get_one(type(bookmark), bookmark.id).entry_id == entry_id
    assert library.dataset(ARCHIVE).health == "healthy"
    assert (library.count(), library.count(presence="missing")) == (11, 0)


def test_two_copies_of_a_deleted_file_are_not_a_move(library: Library):
    entry_id, content_id = library.entry_id(SESSION_2), library.content_of(SESSION_2).id
    library.copy(SESSION_2, f"{RUN_A}/One.mp4")
    library.move(SESSION_2, f"{RUN_A}/Two.mp4")

    library.scan()

    assert library.db.get_one(Entry, entry_id).presence == "missing"
    # The bytes were compared completely, so bookmarks on a second of the video are on both copies.
    assert library.content_of(f"{RUN_A}/One.mp4").id == content_id
    assert library.content_of(f"{RUN_A}/Two.mp4").id == content_id
    assert {match.entry_id for match in library.matches("possible_move")} == {entry_id}
    assert len(library.matches("possible_move")) == 2


def test_an_exact_copy_is_a_second_file_with_the_same_content(library: Library):
    library.copy(SESSION_2, f"{RUN_A}/Session 2 copy.mp4")
    library.scan()

    assert library.count() == 12
    assert library.content_of(f"{RUN_A}/Session 2 copy.mp4").id == library.content_of(SESSION_2).id

    original_id = library.entry_id(SESSION_2)
    library.delete(SESSION_2)
    library.scan()

    # Both were seen side by side, so the copy is not the original under a new name.
    assert library.db.get_one(Entry, original_id).presence == "missing"
    assert library.matches("possible_move") == []


# ---------------------------------------------------------------- replaced, deleted and returning files


def test_other_bytes_at_a_path_become_a_new_version(library: Library):
    entry_id, old_content_id = library.entry_id(SESSION_2), library.content_of(SESSION_2).id
    library.write(SESSION_2, b"another recording")

    result = library.scan()

    entry = library.entry(SESSION_2)
    assert (entry.id, result["changed"], result["added"]) == (entry_id, 1, 0)
    assert entry.content_id != old_content_id

    versions = library.db.scalars(
        select(EntryContent).where(EntryContent.entry_id == entry_id).order_by(EntryContent.valid_from)
    ).all()
    assert [(version.content_id, version.valid_to is None) for version in versions] == [
        (old_content_id, False),
        (entry.content_id, True),
    ]


def test_a_deleted_file_is_missing_and_comes_back_as_itself(library: Library):
    path = "Recordings/2025/Terraria/Run B/Notes/Capture.ridge"
    entry_id = library.entry_id(path)
    library.move(path, "aside.ridge")
    library.scan()

    assert library.db.get_one(Entry, entry_id).presence == "missing"
    assert library.count() == 10

    library.move("aside.ridge", path)
    library.scan()

    assert library.entry_id(path) == entry_id
    assert (library.count(), library.count(presence="missing")) == (11, 0)


def test_a_new_file_at_the_path_of_a_deleted_one_is_a_new_version(library: Library):
    entry_id, old_content_id = library.entry_id(SESSION_2), library.content_of(SESSION_2).id
    library.delete(SESSION_2)
    library.scan()
    library.write(SESSION_2, b"another recording")

    result = library.scan()

    assert library.entry_id(SESSION_2) == entry_id
    assert library.content_of(SESSION_2).id != old_content_id
    assert result["changed"] == 1


def test_a_file_that_moves_to_the_path_of_a_deleted_one_stays_itself(library: Library):
    deleted, moved = library.entry_id(SESSION_2), library.entry_id(SESSION_10)
    library.delete(SESSION_2)
    library.scan()
    library.move(SESSION_10, SESSION_2)

    library.scan()

    assert library.entry_id(SESSION_2) == moved
    assert [entry.id for entry in library.find(SESSION_2, "missing")] == [deleted]


def test_a_deleted_file_that_turns_up_elsewhere_is_the_same_file(library: Library):
    entry_id = library.entry_id(SESSION_2)
    library.move(SESSION_2, "aside.mp4")
    library.scan()
    library.move("aside.mp4", "Recordings/2025/Returned.mp4")

    library.scan()

    assert library.entry_id("Recordings/2025/Returned.mp4") == entry_id
    assert library.count() == 11


# ---------------------------------------------------------------- hidden files


def test_a_hidden_file_stays_hidden_through_a_rename(library: Library):
    library.entry(SESSION_2).hidden_at = clock.now()
    library.move(SESSION_2, f"{RUN_A}/Session 3.mp4")

    library.scan()

    assert library.entry(f"{RUN_A}/Session 3.mp4").hidden_at is not None


@pytest.mark.parametrize("delete_first", [False, True])
def test_a_new_recording_at_a_hidden_path_is_shown(library: Library, delete_first: bool):
    library.entry(SESSION_2).hidden_at = clock.now()
    library.db.flush()

    if delete_first:
        library.delete(SESSION_2)
        library.scan()

    library.write(SESSION_2, b"another recording")
    library.scan()

    assert library.entry(SESSION_2).hidden_at is None
    assert library.changes("file.replaced")["was_hidden"] is True


def test_a_copy_of_a_hidden_file_is_visible(library: Library):
    library.entry(SESSION_2).hidden_at = clock.now()
    library.copy(SESSION_2, f"{RUN_A}/Copy.mp4")

    library.scan()

    assert library.entry(f"{RUN_A}/Copy.mp4").hidden_at is None
    assert library.entry(SESSION_2).hidden_at is not None


# ---------------------------------------------------------------- files that are still being written


def let_time_pass(library: Library, amount: timedelta = timedelta(minutes=5)) -> None:
    """Makes the jobs that wait for a later moment due."""
    library.db.execute(update(Job).where(Job.state == "queued").values(run_after=clock.now() - amount))


def test_a_growing_file_is_processed_once_it_is_finished(library: Library):
    path = "Recordings/2025/Terraria/Run B/New.mp4"
    library.write(path, b"first part", age=0)

    assert library.scan()["growing"] == 1
    entry = library.entry(path)
    assert (entry.stability, entry.content_id) == ("growing", None)
    assert library.ready == []

    library.write(path, b"first part and the rest", age=0)
    let_time_pass(library)
    library.work()
    assert library.entry(path).stability == "growing"

    # Nobody asks for this scan: the last one planned it.
    library.set_age(path, 600)
    let_time_pass(library)
    library.work()

    finished = library.entry(path)
    assert (finished.id, finished.stability, finished.size_bytes) == (entry.id, "stable", 23)
    assert library.ready == [(finished.content_id, finished.id)]


def test_scans_that_see_the_same_growing_file_plan_one_more_look(library: Library):
    library.write(f"{RUN_A}/New.mp4", b"part", age=0)

    library.scan()
    library.scan(RECORDINGS)

    assert library.db.scalar(select(func.count()).select_from(Job).where(Job.state == "queued")) in (1, 2)


def test_a_file_with_a_time_in_the_future_is_finished_when_it_stops_changing(library: Library):
    save_scan_settings(library.db, ScanSettings(stable_after_seconds=5))
    path = f"{RUN_A}/Tomorrow.mp4"
    library.write(path, b"from a camera with a wrong clock", age=-86400)
    library.scan()
    entry = library.entry(path)
    assert entry.stability == "growing"

    entry.file_identity = {
        **(entry.file_identity or {}),
        "since": (clock.now() - timedelta(minutes=1)).isoformat(),
    }
    library.db.flush()
    library.scan()

    assert library.entry(path).stability == "stable"


def test_a_file_that_is_written_over_shows_nothing_until_it_is_finished(library: Library):
    old_content_id = library.content_of(SESSION_2).id
    library.write(SESSION_2, b"half", age=0)
    library.scan()

    entry = library.entry(SESSION_2)
    assert (entry.stability, entry.content_id) == ("growing", None)

    library.set_age(SESSION_2, 600)
    library.scan()
    assert library.entry(SESSION_2).content_id not in (None, old_content_id)


def test_a_file_that_was_copied_slowly_and_then_deleted_is_a_move(library: Library):
    entry_id = library.entry_id(SESSION_2)
    new_path = f"{RUN_A}/Session 3.mp4"
    library.move(SESSION_2, new_path)
    library.set_age(new_path, 0)
    library.scan()
    assert library.db.get_one(Entry, entry_id).presence == "missing"

    bookmark = library.bookmark(new_path)
    library.set_age(new_path, 600)
    library.scan()

    assert library.entry_id(new_path) == entry_id
    assert library.db.get_one(type(bookmark), bookmark.id).entry_id == entry_id
    assert library.count() == 11


# ---------------------------------------------------------------- large files


def test_a_large_file_is_recognised_by_samples_and_time(big_library: Library):
    entry_id, content_id = big_library.entry_id(SESSION_2), big_library.content_of(SESSION_2).id
    assert big_library.content_of(SESSION_2).fingerprint_kind == "sampled"
    big_library.move(SESSION_2, f"{RUN_A}/Session 3.mp4")

    big_library.scan()

    moved = big_library.entry(f"{RUN_A}/Session 3.mp4")
    assert (moved.id, moved.content_id) == (entry_id, content_id)
    assert big_library.changes("file.moved")["recognised_by"] == "samples"


def test_a_large_file_with_another_time_is_only_a_possible_move(big_library: Library):
    entry_id, content_id = big_library.entry_id(SESSION_2), big_library.content_of(SESSION_2).id
    new_path = f"{RUN_A}/Session 3.mp4"
    big_library.move(SESSION_2, new_path)
    big_library.set_age(new_path, 7200)

    big_library.scan()

    found = big_library.entry(new_path)
    assert found.id != entry_id and found.content_id != content_id
    [match] = big_library.matches("possible_move")
    assert (match.entry_id, match.other_entry_id) == (entry_id, found.id)


def test_large_files_with_equal_samples_do_not_share_their_content(big_library: Library):
    data = bytearray(b"x" * 100_000)
    big_library.write(f"{RUN_A}/One.mp4", bytes(data))
    data[50] = ord("x")
    # Between two samples: 8 samples of 64 bytes, spread over the file.
    data[1000] = ord("y")
    big_library.write(f"{RUN_A}/Other.mp4", bytes(data))

    big_library.scan()

    assert big_library.content_of(f"{RUN_A}/One.mp4").id != big_library.content_of(f"{RUN_A}/Other.mp4").id
    assert len(big_library.matches("possible_duplicate")) == 1


# ---------------------------------------------------------------- names


def test_a_name_that_is_not_utf8_is_listed_and_can_move(library: Library):
    folder = os.fsencode(library.path(RUN_A))
    file = Path(os.fsdecode(folder + b"/caf\xe9.mp4"))
    file.write_bytes(b"synthetic")
    os.utime(file, (0, 0))
    library.scan()
    entry = library.entry(f"{RUN_A}/caf\\xe9.mp4")
    assert entry.path_bytes == b"2024/Terraria/Run A/caf\xe9.mp4"

    file.rename(os.fsdecode(folder + b"/th\xe9.mp4"))
    library.scan()
    assert library.entry_id(f"{RUN_A}/th\\xe9.mp4") == entry.id


def test_links_are_never_followed(library: Library, tmp_path):
    (tmp_path / "private.mp4").write_bytes(b"private")
    library.path(f"{RUN_A}/link.mp4").symlink_to(tmp_path / "private.mp4")
    library.path(f"{RUN_A}/loop").symlink_to(library.path(RUN_A))

    library.scan()

    assert library.count() == 11
    assert library.run("Recordings/2024").state == "complete"
    assert len(library.detail("Recordings/2024")["skipped"]) == 2


# ---------------------------------------------------------------- interrupted scans


def test_a_stopped_scan_changes_nothing(library: Library, monkeypatch):
    before = library.snapshot()
    library.move(SESSION_2, f"{RUN_A}/Session 3.mp4")

    def stop(*_arguments, **_options):
        raise JobCancelled

    monkeypatch.setattr("runback.sources.scan.observe_dataset", stop)
    job = request_scan(library.db, ScanRequest())
    library.db.commit()
    library._run_jobs()
    library.db.expire_all()

    assert library.db.get_one(Job, job.id).state == "cancelled"
    assert library.snapshot() == before
    assert library.db.scalar(select(func.count()).select_from(ScanRun).where(ScanRun.state == "running")) == 0


def test_a_restarted_scan_uses_the_fingerprints_it_already_took(shares: Library, monkeypatch):
    real_conclusion = scan._Conclusion.save
    taken = []

    def count(files, path, size):
        taken.append(path)
        return take_fingerprint(files, path, size)

    def fail(*_arguments):
        raise RuntimeError("the worker crashed")

    monkeypatch.setattr("runback.sources.observe.take_fingerprint", count)
    monkeypatch.setattr(scan._Conclusion, "save", fail)
    request_scan(shares.db, ScanRequest())
    shares.db.commit()
    shares._run_jobs()
    assert (len(taken), shares.count()) == (11, 0)

    monkeypatch.setattr(scan._Conclusion, "save", real_conclusion)
    let_time_pass(shares)
    shares.work()

    assert (len(taken), shares.count()) == (11, 11)
