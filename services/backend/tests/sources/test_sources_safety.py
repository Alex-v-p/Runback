"""What a scan must not conclude: lost mounts, wrong mounts, refusals and half-finished listings."""

import os
from collections.abc import Callable
from pathlib import Path

import pytest

from runback.core.errors import Conflict
from runback.sources.contracts import (
    ContentUnavailable,
    DirectoryListing,
    FileSource,
    ListingError,
    RootStatus,
)
from runback.sources.local import LocalFileSource
from runback.sources.models import Entry
from runback.sources.scan import confirm_question
from runback.sources.service import availability, open_content
from runback.sources.service import file_source as open_source
from tests.sources.conftest import (
    ARCHIVE,
    LOOKOUT,
    MOBILE,
    RECORDINGS,
    RUN_A,
    SESSION_2,
    SESSION_10,
    Library,
)

YEAR = "Recordings/2024"
OTHER_YEAR = "Recordings/2025"


def availability_of(library: Library, path: str) -> str:
    entry = library.entry(path)

    return availability(entry, library.source(path.partition("/")[0]), library.dataset(YEAR))


# ---------------------------------------------------------------- a year or a share that is away


def test_a_year_that_is_gone_is_offline_and_keeps_its_files(library: Library):
    before = library.snapshot()
    library.move(YEAR, "aside")

    library.scan()

    assert library.dataset(YEAR).health == "offline"
    assert library.source(RECORDINGS).health == "degraded"
    assert library.dataset(OTHER_YEAR).health == "healthy"
    assert library.snapshot() == before
    assert availability_of(library, SESSION_2) == "offline"

    library.move("aside", YEAR)
    library.scan()

    assert library.dataset(YEAR).health == "healthy"
    assert library.snapshot() == before
    assert len(library.events("dataset.unavailable")) == len(library.events("dataset.available")) == 1


def test_a_share_that_is_gone_is_offline_as_a_whole(library: Library):
    before = library.snapshot()
    library.move(ARCHIVE, "aside")

    library.scan()

    assert library.source(ARCHIVE).health == "offline"
    assert library.source(RECORDINGS).health == "healthy"
    assert library.snapshot() == before
    # One event for the share, not one for each of its years.
    assert len(library.events("source.unavailable")) == 1
    assert library.events("dataset.unavailable") == []

    library.move("aside", ARCHIVE)
    library.scan()
    assert library.source(ARCHIVE).health == "healthy"
    assert library.snapshot() == before


def test_an_empty_share_is_not_an_emptied_one(library: Library):
    before = library.snapshot()
    library.move(ARCHIVE, "aside")
    library.path(ARCHIVE).mkdir()

    library.scan()

    assert library.source(ARCHIVE).health == "unverified"
    assert library.snapshot() == before


@pytest.mark.parametrize("year", [YEAR, "Recordings-Archive/2019"], ids=["with files", "with folders only"])
def test_an_empty_mount_point_asks_and_changes_nothing(library: Library, year: str):
    before = library.snapshot()
    library.move(year, "aside")
    library.path(year).mkdir()

    library.scan()

    assert library.dataset(year).health == "unverified"
    assert library.run(year).state == "needs_confirmation"
    assert library.snapshot() == before
    assert library.dataset(OTHER_YEAR).health == "healthy"


def test_an_emptied_year_is_missing_after_the_owner_confirms(library: Library):
    ids = [library.entry_id(path) for path in (SESSION_2, SESSION_10, MOBILE, LOOKOUT)]
    library.move(YEAR, "aside")
    library.path(YEAR).mkdir()
    library.scan()

    assert library.confirm(YEAR)["confirmation"] == "applied"
    assert {library.db.get_one(Entry, entry_id).presence for entry_id in ids} == {"missing"}
    assert library.dataset(YEAR).health == "healthy"
    assert len(library.events("scan.confirmed")) == 1

    library.path(YEAR).rmdir()
    library.move("aside", YEAR)
    library.scan()
    assert [library.entry_id(path) for path in (SESSION_2, SESSION_10, MOBILE, LOOKOUT)] == ids
    assert (library.count(), library.count(presence="missing")) == (11, 0)


# ---------------------------------------------------------------- more than half of the files


def test_half_of_a_year_may_go_without_a_question(library: Library):
    library.delete(SESSION_2)
    library.delete(SESSION_10)

    assert library.scan()["missing"] == 2
    assert library.dataset(YEAR).health == "healthy"


def test_more_than_half_of_a_year_is_a_question(library: Library):
    before = library.snapshot()

    for path in (SESSION_2, SESSION_10, MOBILE):
        library.delete(path)

    library.scan()

    run, detail = library.run(YEAR), library.detail(YEAR)
    assert (run.state, len(detail["lost"]), detail["known_files"]) == ("needs_confirmation", 3, 4)
    assert library.snapshot() == before

    library.confirm(YEAR)
    assert library.count(presence="missing") == 3
    assert availability_of(library, LOOKOUT) == "available"


def test_a_question_that_stays_open_is_asked_once(library: Library):
    for path in (SESSION_2, SESSION_10, MOBILE):
        library.delete(path)

    for _ in range(3):
        library.scan()

    assert len(library.events("scan.needs_confirmation")) == 1
    # Those of the first scan, one per source.
    assert len(library.events("scan.finished")) == 2


def test_files_that_came_back_before_the_answer_are_not_missing(library: Library):
    before = library.snapshot()

    for index, path in enumerate((SESSION_2, SESSION_10, MOBILE)):
        library.move(path, f"aside {index}")

    library.scan()

    for index, path in enumerate((SESSION_2, SESSION_10, MOBILE)):
        library.move(f"aside {index}", path)

    assert library.confirm(YEAR)["confirmation"] == "not_needed"
    assert library.snapshot() == before


def test_a_year_that_went_away_before_the_answer_is_not_emptied(library: Library):
    before = library.snapshot()

    for path in (SESSION_2, SESSION_10, MOBILE):
        library.delete(path)

    library.scan()
    library.move(YEAR, "aside")

    assert library.confirm(YEAR)["confirmation"] == "changed"
    assert library.dataset(YEAR).health == "offline"
    assert library.snapshot() == before


def test_an_answer_does_not_cover_files_that_went_later(library: Library):
    before = library.snapshot()

    for path in (SESSION_2, SESSION_10, MOBILE):
        library.delete(path)

    library.scan()
    library.delete(LOOKOUT)

    assert library.confirm(YEAR)["confirmation"] == "changed"
    assert library.snapshot() == before
    assert library.run(YEAR).state == "needs_confirmation"


def test_an_old_question_cannot_be_answered(library: Library):
    for path in (SESSION_2, SESSION_10, MOBILE):
        library.delete(path)

    library.scan()
    old_run_id = library.run(YEAR).id
    library.delete(LOOKOUT)
    library.scan()

    with pytest.raises(Conflict):
        confirm_question(library.db, old_run_id)


def test_files_that_moved_out_are_not_counted_as_lost(library: Library):
    ids = {path: library.entry_id(path) for path in (SESSION_2, SESSION_10, MOBILE, LOOKOUT)}
    library.move(RUN_A, "Recordings/2025/Terraria/Run A")

    library.scan()

    assert library.dataset(YEAR).health == "healthy"

    for path, entry_id in ids.items():
        assert library.entry_id(path.replace("2024", "2025")) == entry_id


def test_the_only_file_of_a_year_asks_before_it_is_replaced(library: Library):
    path = "Recordings-Archive/2023/Minecraft/Session 2.mp4"
    content_id = library.content_of(path).id
    library.write(path, b"a different recording")

    library.scan()

    assert library.run("Recordings-Archive/2023").state == "needs_confirmation"
    assert library.content_of(path).id == content_id

    # Until then the new bytes are not shown under the marks of the old ones.
    with pytest.raises(ContentUnavailable) as failure:
        open_content(library.db, content_id)

    assert failure.value.reason == "changed"

    library.confirm("Recordings-Archive/2023")
    assert library.content_of(path).id != content_id


# ---------------------------------------------------------------- the wrong disk


@pytest.mark.parametrize("fixture", ["library", "big_library"])
def test_swapped_years_ask_and_change_nothing(fixture: str, request: pytest.FixtureRequest):
    library: Library = request.getfixturevalue(fixture)
    before = library.snapshot()
    library.swap(YEAR, OTHER_YEAR)

    library.scan()

    assert library.run(YEAR).state == library.run(OTHER_YEAR).state == "needs_confirmation"
    assert library.snapshot() == before

    library.swap(YEAR, OTHER_YEAR)
    library.scan()

    assert library.dataset(YEAR).health == library.dataset(OTHER_YEAR).health == "healthy"
    assert library.snapshot() == before


def test_confirming_swapped_years_moves_the_files_with_their_identity(library: Library):
    ids = {path: library.entry_id(path) for path in (SESSION_2, SESSION_10, MOBILE, LOOKOUT)}
    library.swap(YEAR, OTHER_YEAR)
    library.scan()

    library.confirm(YEAR)
    library.confirm(OTHER_YEAR)

    for path, entry_id in ids.items():
        assert library.entry_id(path.replace("2024", "2025")) == entry_id

    assert library.count() == 11


def test_another_year_mounted_in_place_of_this_one_is_not_added(library: Library):
    before = library.snapshot()
    library.move(YEAR, "aside")
    library.copy_year(OTHER_YEAR, YEAR)

    library.scan()

    assert library.dataset(YEAR).health == "unverified"
    assert library.dataset(OTHER_YEAR).health == "healthy"
    assert library.snapshot() == before


# ---------------------------------------------------------------- refusals and interruptions


@pytest.fixture
def break_source(monkeypatch: pytest.MonkeyPatch) -> Callable[[type[LocalFileSource]], None]:
    """Replaces the file system of every share by one that fails in some way."""

    def use(broken: type[LocalFileSource]) -> None:

        def file_source(source) -> FileSource:
            files = open_source(source)
            assert isinstance(files, LocalFileSource)

            return broken(files._mount, files._root_path)

        monkeypatch.setattr("runback.sources.scan.file_source", file_source)

    return use


def test_a_refusal_halfway_adds_files_but_marks_nothing_missing(library: Library, break_source):
    class Denied(LocalFileSource):
        def list_directory(self, relative_path: str) -> DirectoryListing:
            if relative_path.endswith("Run A/Mobile"):
                return DirectoryListing((), complete=False, errors=(ListingError(relative_path, "denied"),))

            return super().list_directory(relative_path)

    library.delete(SESSION_2)
    library.write(f"{RUN_A}/New.mp4", b"new")
    break_source(Denied)

    library.scan()

    assert library.run(YEAR).state == "incomplete"
    assert library.dataset(YEAR).health == "degraded"
    assert library.entry(SESSION_2).presence == "present"
    assert library.entry(MOBILE).presence == "present"
    assert library.entry(f"{RUN_A}/Mobile").access == "denied"
    assert library.entry(f"{RUN_A}/New.mp4").content_id is not None


def test_a_year_that_disappears_halfway_changes_nothing(library: Library, break_source):
    before = library.snapshot()

    class Disappearing(LocalFileSource):
        def list_directory(self, relative_path: str) -> DirectoryListing:
            if relative_path.startswith("2024/Terraria"):
                aside = self._mount / "aside"

                if self._root_path == RECORDINGS and not aside.exists():
                    (self._mount / YEAR).rename(aside)

            return super().list_directory(relative_path)

    break_source(Disappearing)
    library.write(f"{OTHER_YEAR}/New.mp4", b"new")
    library.scan()

    assert library.run(YEAR).state == "incomplete"
    assert library.dataset(YEAR).health == "offline"
    assert before <= library.snapshot()
    # The other years are finished normally.
    assert library.entry(f"{OTHER_YEAR}/New.mp4").content_id is not None


def test_a_mount_that_turns_empty_halfway_changes_nothing(library: Library, break_source):
    before = library.snapshot()

    class Emptied(LocalFileSource):
        checks = 0

        def check(self, dataset_path: str) -> RootStatus:
            status = super().check(dataset_path)

            if dataset_path == "2024":
                Emptied.checks += 1

                if Emptied.checks > 1:
                    return RootStatus("unverified", {**status.evidence, "is_empty": True})

            return status

    break_source(Emptied)
    library.delete(SESSION_2)
    library.scan()

    assert library.run(YEAR).state == "incomplete"
    assert library.snapshot() == before


@pytest.mark.skipif(os.geteuid() == 0, reason="root may read everything")
def test_a_year_without_permission_is_denied(library: Library):
    before = library.snapshot()
    library.path(YEAR).chmod(0)

    try:
        library.scan()
    finally:
        library.path(YEAR).chmod(0o755)

    assert library.dataset(YEAR).health == "denied"
    assert library.snapshot() == before
    assert availability_of(library, SESSION_2) == "no_access"


@pytest.mark.skipif(os.geteuid() == 0, reason="root may read everything")
def test_one_unreadable_file_does_not_stop_the_rest(shares: Library):
    shares.path(SESSION_2).chmod(0)

    shares.scan()

    assert shares.count() == 11
    assert shares.entry(SESSION_2).access == "denied"
    assert shares.run(YEAR).state == "complete"

    shares.path(SESSION_2).chmod(0o644)
    shares.scan()
    assert (shares.entry(SESSION_2).access, shares.entry(SESSION_2).content_id is None) == ("ok", False)


def test_a_scan_never_changes_a_file(library: Library):
    def listing() -> dict[Path, tuple[int, int]]:
        return {path: (path.stat().st_mtime_ns, path.stat().st_size) for path in library.root.rglob("*")}

    library.move(SESSION_2, f"{RUN_A}/Session 3.mp4")
    library.write(SESSION_10, b"other")
    before = listing()

    library.scan()

    assert listing() == before
