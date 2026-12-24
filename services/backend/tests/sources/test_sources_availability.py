"""The state of a file, the order of states, and whether a file may be read now."""

import os
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback import features
from runback.core import clock
from runback.core.errors import NotFound
from runback.library.availability import FolderDataset, availability, folder_dataset_condition
from runback.library.models import PlaybackPosition
from runback.media.models import MediaProbe, ProbeState
from runback.sources import availability as states
from runback.sources.availability import FILE_STATE_ORDER, FileStateName, FileStatus, file_status
from runback.sources.local import LocalFileSource
from runback.sources.models import Content, ContentMatch, Dataset, Entry, Health, ScanRun, Source
from runback.sources.routes_availability import router
from tests.library.builder import LibraryBuilder

FOOTAGE = b"synthetic footage"
PATH = "2024/Terraria/Run A/Session 2.mp4"


class Library:
    """One video in a source, in the database as a finished scan leaves it."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.build = LibraryBuilder(db)
        self.source = self.build.source("Recordings")
        self.build.folder(self.source, "2024/Terraria/Run A")
        self.entry = self.build.video(self.source, PATH)
        self.dataset = self.build.dataset(self.source, "2024")
        assert self.entry.content_id is not None
        self.content_id: UUID = self.entry.content_id

    def status(self, entry: Entry | None = None) -> FileStatus:
        self.db.flush()

        return file_status(self.db, (entry or self.entry).id)

    def copy(self, key: str = "Archive") -> Entry:
        """The same bytes in another source."""
        source = self.build.source(key)

        content = self.db.get_one(Content, self.content_id)

        return self.build.file(source, "Terraria/Session 2.mp4", content)


@pytest.fixture
def library(db: Session) -> Library:
    return Library(db)


def _replaced(library: Library) -> None:
    """Other bytes that were not looked at yet."""
    library.build.replace(library.entry, library.build.content("video"))
    library.entry.content_id = None


def _perhaps_moved(library: Library) -> None:
    gone = library.build.video(library.source, "2024/Terraria/Run A/Old name.mp4")
    assert gone.content_id is not None
    library.db.add(
        ContentMatch(
            content_id=gone.content_id,
            other_content_id=library.content_id,
            entry_id=gone.id,
            other_entry_id=library.entry.id,
            reason="possible_move",
        )
    )


def _probe(library: Library, state: ProbeState) -> None:
    library.db.get_one(MediaProbe, library.content_id).state = state


# One way to bring about each state that the records of one file can give.
CAUSES: dict[FileStateName, Callable[[Library], None]] = {
    "source_removed": lambda library: setattr(library.source, "removed_at", clock.now()),
    "left_out": lambda library: setattr(library.dataset, "left_out_at", clock.now()),
    "not_allowed": lambda library: setattr(library.entry, "access", "denied"),
    "cant_be_reached": lambda library: setattr(library.dataset, "health", "offline"),
    "no_longer_in_folder": lambda library: setattr(library.entry, "presence", "missing"),
    "file_changed": _replaced,
    "still_recording": lambda library: setattr(library.entry, "stability", "growing"),
    "not_ready": lambda library: _probe(library, "pending"),
    "couldnt_be_read": lambda library: _probe(library, "failed"),
    "damaged_ending": lambda library: _probe(library, "partial"),
    "perhaps_moved": _perhaps_moved,
    "hidden": lambda library: setattr(library.entry, "hidden_at", clock.now()),
}

# Pairs that no file can have: each says something else about the same bytes.
ABOUT_THE_BYTES: set[FileStateName] = {"file_changed", "not_ready", "couldnt_be_read", "damaged_ending"}
EXCLUSIVE: list[set[FileStateName]] = [
    ABOUT_THE_BYTES,
    {"still_recording", "not_ready"},
    {"still_recording", "couldnt_be_read"},
    {"still_recording", "damaged_ending"},
    # Bytes that are growing are not compared with the earlier ones.
    {"still_recording", "file_changed"},
]


def _can_both_hold(first: FileStateName, second: FileStateName) -> bool:
    pair = {first, second}

    return not any(pair <= group for group in EXCLUSIVE)


# ---------------------------------------------------------------- order


@pytest.mark.parametrize(("first", "second"), list(combinations(FILE_STATE_ORDER, 2)))
def test_the_earlier_state_of_a_pair_is_the_label(first: FileStateName, second: FileStateName):
    assert states.in_order([second, first]) == (first, second)


def test_the_order_is_that_of_rule_23():
    assert FILE_STATE_ORDER == (
        "source_removed",
        "left_out",
        "not_allowed",
        "cant_be_reached",
        "no_longer_in_folder",
        "not_checked_yet",
        "file_changed",
        "still_recording",
        "not_ready",
        "couldnt_be_read",
        "locked",
        "cant_open_here",
        "after_end",
        "in_damaged_part",
        "damaged_ending",
        "perhaps_moved",
        "hidden",
    )


@pytest.mark.parametrize("state", list(CAUSES))
def test_each_cause_gives_its_state(library: Library, state: FileStateName):
    CAUSES[state](library)

    assert library.status().states == (state,)


@pytest.mark.parametrize(
    ("first", "second"),
    [pair for pair in combinations(CAUSES, 2) if _can_both_hold(*pair)],
)
def test_two_causes_give_both_states_in_order(library: Library, first: FileStateName, second: FileStateName):
    CAUSES[second](library)
    CAUSES[first](library)

    assert library.status().states == states.in_order([first, second])


def test_a_healthy_file_has_no_state(library: Library):
    status = library.status()

    assert (status.states, status.can_play, status.can_download) == ((), True, True)


# ---------------------------------------------------------------- away is not gone


@pytest.mark.parametrize("health", ["offline", "unverified", "unknown"])
def test_a_place_that_is_not_there_never_reads_as_gone(library: Library, health: Health):
    library.dataset.health = health

    assert "no_longer_in_folder" not in library.status().states


def test_a_file_that_was_gone_reads_as_away_while_its_place_is(library: Library):
    library.entry.presence = "missing"
    library.source.enabled = False

    assert library.status().states == ("cant_be_reached", "no_longer_in_folder")


def test_a_folder_that_was_left_out_covers_what_is_below_it(library: Library):
    folder = library.build.find(library.source, "2024/Terraria")
    assert folder is not None
    folder.left_out_at = clock.now()

    assert library.status().label == "left_out"


# ---------------------------------------------------------------- a year that waits for the owner


def _ask_about_the_year(
    library: Library, lost: list[Entry], changed: list[Entry], *, keeps_displaced: bool = True
) -> None:
    library.dataset.health = "unverified"
    detail = {
        "lost": [str(entry.id) for entry in lost],
        "changed": [str(entry.id) for entry in changed],
    }

    if keeps_displaced:
        detail["displaced"] = [str(entry.id) for entry in lost]

    library.db.add(
        ScanRun(
            dataset_id=library.dataset.id,
            generation=2,
            trigger="owner",
            state="needs_confirmation",
            detail=detail,
        )
    )


def test_in_a_waiting_year_without_the_list_of_what_was_seen_everything_is_away(library: Library):
    library.build.video(library.source, "2024/Terraria/Run A/Session 3.mp4")
    _ask_about_the_year(library, lost=[], changed=[], keeps_displaced=False)

    assert library.status().states == ("cant_be_reached",)


def test_in_a_waiting_year_what_is_not_there_is_away_and_the_rest_works(library: Library):
    there = library.build.video(library.source, "2024/Terraria/Run A/Session 3.mp4")
    _ask_about_the_year(library, lost=[library.entry], changed=[])

    lost = library.status()

    assert (lost.states, lost.waits_for_confirmation) == (("cant_be_reached",), True)
    assert library.status(there).can_play


def test_in_a_waiting_year_a_changed_file_does_not_play(library: Library):
    _ask_about_the_year(library, lost=[library.entry], changed=[library.entry])

    status = library.status()

    assert (status.label, status.can_play, status.can_download) == ("file_changed", False, False)


def test_a_year_in_doubt_without_a_question_is_away(library: Library):
    library.dataset.health = "unverified"

    assert library.status().states == ("cant_be_reached",)


# ---------------------------------------------------------------- earlier versions


def test_a_changed_file_keeps_its_label_while_the_owners_work_is_on_the_earlier_one(library: Library):
    library.db.add(PlaybackPosition(content_id=library.content_id, position_ms=1000))
    library.build.replace(library.entry, library.build.content("video"))
    assert library.entry.content_id is not None
    library.build.describe_video(library.entry.content_id)

    status = library.status()

    assert (status.label, status.change, status.can_play) == ("file_changed", "looked_at", True)


def test_a_changed_file_without_the_owners_work_is_a_normal_file(library: Library):
    library.build.replace(library.entry, library.build.content("video"))
    assert library.entry.content_id is not None
    library.build.describe_video(library.entry.content_id)

    assert library.status().states == ()


def test_a_changed_file_that_was_not_looked_at_does_not_play(library: Library):
    _replaced(library)

    status = library.status()

    assert (status.change, status.can_play, status.can_download) == ("not_looked_at", False, False)


# ---------------------------------------------------------------- joined files


def test_a_joined_number_leads_to_the_kept_file(library: Library):
    found = library.build.video(library.source, "2024/Terraria/Run A/Moved.mp4")
    between = library.build.video(library.source, "2024/Terraria/Run A/Between.mp4")
    found.presence = "missing"
    between.presence = "missing"
    found.joined_into_id = between.id
    between.joined_into_id = library.entry.id

    status = library.status(found)

    assert (status.entry_id, status.states) == (library.entry.id, ())


def test_a_number_nobody_knows_is_not_found(library: Library):
    with pytest.raises(NotFound):
        file_status(library.db, uuid4())


# ---------------------------------------------------------------- the same bytes elsewhere


@pytest.mark.parametrize("state", ["not_allowed", "cant_be_reached", "no_longer_in_folder"])
def test_the_same_bytes_elsewhere_play_and_the_label_stays(library: Library, state: FileStateName):
    copy = library.copy()
    CAUSES[state](library)

    status = library.status()

    assert (status.label, status.can_play, status.can_download) == (state, True, True)
    assert status.same_file is not None
    assert (status.same_file.entry_id, status.same_file.source_name, status.same_file.folder) == (
        copy.id,
        "Archive",
        "Terraria",
    )


@pytest.mark.parametrize("state", ["source_removed", "left_out"])
def test_what_the_owner_switched_off_stays_off(library: Library, state: FileStateName):
    library.copy()
    CAUSES[state](library)
    library.dataset.health = "offline"

    status = library.status()

    assert (status.same_file, status.can_play, status.can_download) == (None, False, False)


def test_a_copy_that_is_away_itself_does_not_stand_in(library: Library):
    copy = library.copy()
    library.db.get_one(Source, copy.source_id).health = "offline"
    library.dataset.health = "offline"

    assert library.status().same_file is None


# ---------------------------------------------------------------- the list condition of the library


@pytest.mark.parametrize(
    ("causes", "expected"),
    [
        ([], "available"),
        (["no_longer_in_folder"], "missing"),
        (["no_longer_in_folder", "cant_be_reached"], "offline"),
        (["cant_be_reached", "not_allowed"], "no_access"),
        (["left_out", "not_allowed"], "excluded"),
        (["still_recording"], "growing"),
    ],
    ids=str,
)
def test_lists_use_the_same_order(library: Library, causes: list[FileStateName], expected: str):
    for cause in causes:
        CAUSES[cause](library)

    library.db.flush()
    statement = (
        select(availability())
        .select_from(Entry)
        .join(Source, Source.id == Entry.source_id)
        .join(Dataset, Dataset.id == Entry.dataset_id)
        .outerjoin(FolderDataset, folder_dataset_condition())
        .where(Entry.id == library.entry.id)
    )

    assert library.db.scalar(statement) == expected


def test_lists_see_a_folder_above_that_was_left_out(library: Library):
    for path in ("2024/Terraria", "2024/Terraria/Run A"):
        folder = library.build.find(library.source, path)
        assert folder is not None
        folder.left_out_at = clock.now()

    library.db.flush()
    statement = (
        select(availability())
        .select_from(Entry)
        .join(Source, Source.id == Entry.source_id)
        .join(Dataset, Dataset.id == Entry.dataset_id)
        .outerjoin(FolderDataset, folder_dataset_condition())
        .where(Entry.id == library.entry.id)
    )

    assert library.db.scalar(statement) == "excluded"


# ---------------------------------------------------------------- may this file be read now


class Share(Library):
    """The same, with the files on disk."""

    def __init__(self, db: Session, root: Path) -> None:
        super().__init__(db)
        self.root = root
        self.write(self.entry)

    def path(self, entry: Entry) -> Path:
        source = self.db.get_one(Source, entry.source_id)

        return self.root / source.root_path / entry.relative_path

    def write(self, entry: Entry) -> None:
        """Puts the file on disk and records its facts, as a scan would."""
        path = self.path(entry)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(FOOTAGE)
        facts = LocalFileSource(path.parent).stat(path.name)
        entry.size_bytes = facts.size_bytes
        entry.modified_at = facts.modified_at
        self.db.flush()

    def ask(self) -> states.ReadAnswer:
        self.db.flush()
        self.db.expire_all()

        return states.may_read(self.db, self.entry.id)


@pytest.fixture
def share(db: Session, stores: Path) -> Share:
    return Share(db, stores / "sources")


@pytest.fixture(autouse=True)
def no_hung_checks() -> Iterator[None]:
    states._checks.clear()

    yield

    states._checks.clear()


def test_a_file_that_is_there_may_be_read(share: Share):
    answer = share.ask()

    assert (answer.may_read, answer.from_entry_id, answer.reason) == (True, share.entry.id, None)


def test_a_file_that_was_replaced_since_the_check_may_not(share: Share):
    share.path(share.entry).write_bytes(b"other")

    answer = share.ask()

    assert (answer.may_read, answer.reason, answer.change) == (False, "file_changed", "not_looked_at")


def test_a_file_that_is_gone_since_the_check_counts_as_away(share: Share):
    share.path(share.entry).unlink()
    (share.path(share.entry).parent / "other.txt").touch()

    assert share.ask().reason == "cant_be_reached"


def test_an_empty_share_does_not_say_the_file_is_gone(share: Share):
    share.path(share.entry).unlink()

    for folder in sorted((share.root / "Recordings").rglob("*"), reverse=True):
        folder.rmdir()

    assert share.ask().reason == "cant_be_reached"


@pytest.mark.skipif(os.geteuid() == 0, reason="root may read everything")
def test_a_file_without_permission(share: Share):
    share.path(share.entry).chmod(0)

    assert share.ask().reason == "not_allowed"


def test_a_place_that_is_away_is_not_touched(share: Share, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(LocalFileSource, "stat", lambda *_: pytest.fail("the share was asked"))
    share.source.health = "offline"

    assert share.ask().reason == "cant_be_reached"


def test_a_copy_is_read_when_the_file_is_away(share: Share):
    copy = share.copy()
    share.write(copy)
    share.dataset.health = "offline"

    answer = share.ask()

    assert (answer.may_read, answer.from_entry_id) == (True, copy.id)


def test_a_copy_is_read_when_the_file_has_gone_meanwhile(share: Share):
    copy = share.copy()
    share.write(copy)
    share.path(share.entry).unlink()

    assert share.ask().from_entry_id == copy.id


def test_a_file_that_is_still_recording_is_not_read(share: Share):
    share.entry.stability = "growing"

    assert share.ask().reason == "still_recording"


def test_a_share_that_does_not_answer_counts_as_away(share: Share, monkeypatch: pytest.MonkeyPatch):
    released = threading.Event()
    asked: list[str] = []

    def hang(_source: LocalFileSource, path: str) -> None:
        asked.append(path)
        released.wait(10)
        raise OSError("released")

    monkeypatch.setattr(LocalFileSource, "stat", hang)
    monkeypatch.setattr(states, "READ_CHECK_SECONDS", 0.1)
    started = datetime.now(UTC)

    assert share.ask().reason == "cant_be_reached"
    assert share.ask().reason == "cant_be_reached"
    assert (datetime.now(UTC) - started).total_seconds() < 5
    # The second time the share was left alone.
    assert len(asked) == 1

    released.set()


def test_a_folder_is_not_a_file(share: Share):
    folder = share.build.find(share.source, "2024")
    assert folder is not None

    with pytest.raises(NotFound):
        states.may_read(share.db, folder.id)


# ---------------------------------------------------------------- the endpoint


@pytest.fixture
def routed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Until `features.py` lists the router."""
    if router not in features.ROUTERS:
        monkeypatch.setattr("runback.api.app.ROUTERS", [*features.ROUTERS, router])


def test_the_owner_asks_before_a_download(share: Share, routed: None, signed_in_client: TestClient):
    share.db.commit()

    response = signed_in_client.get(f"/api/sources/files/{share.entry.id}/read-check")

    assert response.status_code == 200
    assert response.json()["may_read"] is True


def test_the_check_needs_a_session(routed: None, client: TestClient, db: Session):
    assert client.get(f"/api/sources/files/{uuid4()}/read-check").status_code == 401
