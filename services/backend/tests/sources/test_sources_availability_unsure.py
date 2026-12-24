"""A file that Runback is unsure about is never "available" and never "gone"."""

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from runback.core import clock
from runback.core.errors import AppError
from runback.documents import service as documents
from runback.documents.models import ImageInfo
from runback.games import reading
from runback.library.availability import FolderDataset, availability, folder_dataset_condition
from runback.library.items import load_item
from runback.library.models import Bookmark, Note, PlaybackPosition
from runback.library.recordings import open_recording
from runback.moments.models import Moment
from runback.sources import availability as states
from runback.sources.availability import FileStatus, file_status
from runback.sources.contracts import ContentUnavailable
from runback.sources.local import LocalFileSource
from runback.sources.models import Access, Content, Dataset, Entry, ScanRun, Source
from runback.sources.owner_data import left_on, versions_with_work_left
from runback.sources.service import open_content
from tests.library.builder import LibraryBuilder

FOOTAGE = b"synthetic footage"
RUN = "2024/Terraria/Run A"


class Share:
    """One video in a source, in the database and on disk, as a finished scan leaves it."""

    def __init__(self, db: Session, root: Path) -> None:
        self.db = db
        self.root = root
        self.build = LibraryBuilder(db)
        self.source = self.build.source("Recordings")
        self.build.folder(self.source, RUN)
        self.entry = self.build.video(self.source, f"{RUN}/Session 2.mp4")
        self.dataset = self.build.dataset(self.source, "2024")
        assert self.entry.content_id is not None
        self.content_id: UUID = self.entry.content_id
        self.write(self.entry)

    def folder(self, path: str) -> Entry:
        folder = self.build.find(self.source, path)
        assert folder is not None

        return folder

    def path(self, entry: Entry) -> Path:
        source = self.db.get_one(Source, entry.source_id)

        return self.root / source.root_path / entry.relative_path

    def write(self, entry: Entry) -> None:
        path = self.path(entry)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(FOOTAGE)
        facts = LocalFileSource(path.parent).stat(path.name)
        entry.size_bytes = facts.size_bytes
        entry.modified_at = facts.modified_at
        assert entry.content_id is not None
        # What a scan records, so that the bytes can really be opened.
        self.db.get_one(Content, entry.content_id).size_bytes = facts.size_bytes
        self.db.flush()

    def copy(self, key: str = "Archive") -> Entry:
        """The same bytes in another source."""
        source = self.build.source(key)
        content = self.db.get_one(Content, self.content_id)
        copy = self.build.file(source, "Terraria/Session 2.mp4", content)
        self.write(copy)

        return copy

    def question(self, lost: list[Entry] | None = None, **detail: object) -> None:
        """The year waits for the owner."""
        self.dataset.health = "unverified"
        self.db.add(
            ScanRun(
                dataset_id=self.dataset.id,
                generation=2,
                trigger="owner",
                state="needs_confirmation",
                detail={"lost": [str(entry.id) for entry in lost or []], **detail},
            )
        )

    def status(self, entry: Entry | None = None) -> FileStatus:
        self.db.flush()

        return file_status(self.db, (entry or self.entry).id)

    def listed(self, entry: Entry | None = None) -> str:
        """What the list condition of the library calls it."""
        self.db.flush()
        statement = (
            select(availability())
            .select_from(Entry)
            .join(Source, Source.id == Entry.source_id)
            .join(Dataset, Dataset.id == Entry.dataset_id)
            .outerjoin(FolderDataset, folder_dataset_condition())
            .where(Entry.id == (entry or self.entry).id)
        )
        found = self.db.scalar(statement)
        assert found is not None

        return found

    def ask(self) -> states.ReadAnswer:
        self.db.commit()
        self.db.expire_all()

        return states.may_read(self.db, self.entry.id)


@pytest.fixture
def share(db: Session, stores: Path) -> Share:
    return Share(db, stores / "sources")


@pytest.fixture(autouse=True)
def no_running_checks() -> Iterator[None]:
    states._checks.clear()

    yield

    states._checks.clear()


# ---------------------------------------------------------------- the table as a whole


def _replaced_unseen(share: Share) -> None:
    share.build.replace(share.entry, share.build.content("video"))
    share.entry.content_id = None


def _moved_in_a_waiting_year(share: Share) -> None:
    share.question(displaced=[str(share.entry.id)])


UNSURE: dict[str, Callable[[Share], object]] = {
    "source stopped": lambda share: setattr(share.source, "removed_at", clock.now()),
    "year left out": lambda share: setattr(share.dataset, "left_out_at", clock.now()),
    "folder above left out": lambda share: setattr(share.folder("2024"), "left_out_at", clock.now()),
    "folder above not allowed": lambda share: setattr(share.folder("2024/Terraria"), "access", "denied"),
    "folder above not readable": lambda share: setattr(share.folder(RUN), "access", "unreadable"),
    "waiting year": lambda share: share.question(),
    "waiting year, lost": lambda share: share.question([share.entry]),
    "moved in a waiting year": _moved_in_a_waiting_year,
    "in an unread folder of a waiting year": lambda share: share.question(displaced=[], unread=[RUN]),
    "year not checked": lambda share: setattr(share.dataset, "health", "unknown"),
    "mount missing": lambda share: setattr(share.source, "health", "unverified"),
    "source off": lambda share: setattr(share.source, "enabled", False),
    "replaced, not looked at": _replaced_unseen,
}


@pytest.mark.parametrize("cause", list(UNSURE))
def test_unsure_is_never_available_and_never_gone(share: Share, cause: str):
    UNSURE[cause](share)

    status = share.status()

    assert not status.can_play
    assert not status.can_download
    assert "no_longer_in_folder" not in status.states
    assert share.listed() not in ("available", "missing")
    assert share.ask().may_read is False


@pytest.mark.parametrize("cause", list(UNSURE))
def test_an_unsure_file_does_not_stand_in_for_an_equal_one(share: Share, cause: str):
    copy = share.copy()
    UNSURE[cause](share)

    assert share.status(copy).copies == () or share.status(copy).can_play
    share.db.get_one(Source, copy.source_id).health = "offline"

    assert share.status(copy).same_file is None


def test_a_joined_number_is_answered_by_the_kept_file(share: Share):
    old = share.build.video(share.source, f"{RUN}/Old.mp4")
    old.presence = "missing"
    old.joined_into_id = share.entry.id

    assert share.status(old).states == ()


def test_a_hidden_file_is_still_there(share: Share):
    share.entry.hidden_at = clock.now()

    assert (share.status().states, share.status().can_play, share.listed()) == (
        ("hidden",),
        True,
        "available",
    )


# ---------------------------------------------------------------- R1: a source that is not used


def test_the_copy_is_preferred_over_an_original_of_a_stopped_source(share: Share):
    other = share.build.source("Archive")
    copy = share.build.video(other, "Session 2 small.mp4")
    assert copy.content_id is not None
    share.build.pair(share.entry, copy)
    share.source.removed_at = clock.now()
    share.db.flush()

    recording = share.build.recording(share.entry)

    assert open_recording(share.db, recording.id).preferred_content_id == copy.content_id


def test_a_file_of_a_stopped_source_is_still_marked_in_lists(share: Share):
    share.source.removed_at = clock.now()
    share.db.flush()

    item = load_item(share.db, share.entry.id)

    assert (item.availability, item.hidden) == ("excluded", True)


def test_games_do_not_call_a_file_of_a_stopped_source_available(share: Share):
    share.source.removed_at = clock.now()
    share.db.flush()
    [row] = reading.load_files(share.db, Entry.id == share.entry.id)

    assert reading.availability(row) != "available"


@pytest.mark.parametrize(("off", "code"), [("source", "file_source_removed"), ("year", "file_left_out")])
def test_the_refusal_of_a_switched_off_file_says_why(share: Share, off: str, code: str):
    target, name = (share.source, "removed_at") if off == "source" else (share.dataset, "left_out_at")
    setattr(target, name, clock.now())
    share.db.flush()

    with pytest.raises(AppError) as refusal:
        documents.open_original(share.db, share.entry)

    assert refusal.value.code == code


def test_a_picture_of_a_stopped_source_is_not_served_from_an_equal_one(share: Share):
    copy = share.copy()
    share.source.removed_at = clock.now()
    share.db.flush()

    assert documents.describe_availability(share.db, share.entry) != "available"
    assert documents.describe_availability(share.db, copy) == "available"

    with pytest.raises(AppError):
        documents.open_original(share.db, share.entry)


# ---------------------------------------------------------------- R2, R3: folders above and waiting years


def test_a_folder_that_is_not_allowed_covers_what_is_below(share: Share):
    share.folder("2024/Terraria").access = "denied"

    assert (share.status().label, share.listed()) == ("not_allowed", "no_access")


def test_a_folder_that_cannot_be_read_covers_what_is_below(share: Share):
    share.folder("2024/Terraria").access = "unreadable"

    assert (share.status().label, share.listed()) == ("cant_be_reached", "offline")


def test_what_a_waiting_year_saw_as_before_works(share: Share):
    share.question(displaced=[])

    assert (share.status().states, share.status().can_play) == ((), True)


@pytest.mark.parametrize("access", ["unreadable", "denied"])
def test_a_read_error_on_the_top_of_a_source_leaves_its_checked_years_alone(share: Share, access: Access):
    top = share.build._add(share.build._entry(share.source, "", None, kind="directory"))
    loose = share.build.video(share.source, "loose.mp4")
    top.access = access
    share.build.dataset(share.source, "").health = "degraded"
    copy = share.copy()

    assert (share.status().states, share.status(share.folder("2024")).states) == ((), ())
    assert share.listed() == "available"
    assert not share.status(loose).can_play
    assert share.listed(loose) != "available"
    assert open_content(share.db, share.content_id).entry.id == share.entry.id
    share.db.get_one(Source, copy.source_id).health = "offline"
    assert share.status(copy).same_file is not None


def test_a_read_error_on_the_year_folder_itself_still_counts(share: Share):
    share.folder("2024").access = "unreadable"

    assert (share.status().label, share.listed()) == ("cant_be_reached", "offline")


# ---------------------------------------------------------------- R4: the server refuses


@pytest.mark.parametrize("marked", ["file", "year", "folder above", "set aside"])
def test_what_is_switched_off_is_not_opened(share: Share, marked: str):
    target = {"file": share.entry, "year": share.dataset, "folder above": share.folder("2024/Terraria")}
    name = "set_aside_at" if marked == "set aside" else "left_out_at"
    # It opens until it is marked.
    assert open_content(share.db, share.content_id).entry.id == share.entry.id
    setattr(target.get(marked, share.entry), name, clock.now())
    share.db.flush()

    with pytest.raises(ContentUnavailable):
        open_content(share.db, share.content_id)


# ---------------------------------------------------------------- R5, R11, R12: stand-ins


@pytest.mark.parametrize(("name", "value"), [("access", "unreadable"), ("stability", "growing")])
def test_a_copy_that_cannot_be_read_does_not_stand_in(share: Share, name: str, value: str):
    setattr(share.copy(), name, value)
    share.dataset.health = "offline"

    assert share.status().same_file is None


def test_a_changed_file_of_a_waiting_year_does_not_stand_in(share: Share):
    copy = share.copy()
    share.question([share.entry], changed=[str(share.entry.id)], displaced=[str(share.entry.id)])
    share.db.get_one(Source, copy.source_id).health = "offline"

    assert share.status(copy).same_file is None


def test_empty_files_do_not_stand_in_for_each_other(share: Share):
    copy = share.copy()
    share.entry.size_bytes = 0
    copy.size_bytes = 0
    share.dataset.health = "offline"

    assert share.status().same_file is None


def test_a_replaced_file_is_not_served_from_a_copy(share: Share):
    share.copy()
    share.path(share.entry).write_bytes(b"other")

    answer = share.ask()

    assert (answer.may_read, answer.reason) == (False, "file_changed")


# ---------------------------------------------------------------- R6: a share that hangs


def test_a_hung_share_takes_one_waiting_check_and_blocks_no_other(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(states, "READ_CHECK_SECONDS", 0.5)
    released = threading.Event()
    started: list[str] = []
    answers: list[str | None] = []

    def hang() -> None:
        started.append("hung")
        released.wait(10)

    def press() -> None:
        answers.append(states._within_time_limit("Recordings", hang, 0.5))

    before = time.monotonic()
    presses = [threading.Thread(target=press) for _ in range(10)]

    for press_thread in presses:
        press_thread.start()

    assert states._within_time_limit("Archive", lambda: None, 0.5) is None

    for press_thread in presses:
        press_thread.join(5)

    assert answers == ["cant_be_reached"] * 10
    assert started == ["hung"]
    assert time.monotonic() - before < 3

    # Once it is known to hang, nobody waits for it.
    again = time.monotonic()
    assert states._within_time_limit("Recordings", hang, 0.5) == "cant_be_reached"
    assert time.monotonic() - again < 0.2

    released.set()


def test_checks_of_a_healthy_share_wait_for_each_other(monkeypatch: pytest.MonkeyPatch):
    answers: list[str | None] = []
    presses = [
        threading.Thread(
            target=lambda: answers.append(states._within_time_limit("Archive", lambda: time.sleep(0.02), 3))
        )
        for _ in range(5)
    ]

    for press_thread in presses:
        press_thread.start()

    for press_thread in presses:
        press_thread.join(5)

    assert answers == [None] * 5


def test_no_transaction_is_open_while_the_share_is_asked(share: Share, monkeypatch: pytest.MonkeyPatch):
    seen: list[bool] = []
    stat = LocalFileSource.stat

    def watch(source: LocalFileSource, path: str):
        seen.append(share.db.in_transaction())

        return stat(source, path)

    monkeypatch.setattr(LocalFileSource, "stat", watch)

    assert share.ask().may_read
    assert seen == [False]


def test_a_copy_still_gets_time_when_the_file_hangs(share: Share, monkeypatch: pytest.MonkeyPatch):
    copy = share.copy()
    released = threading.Event()
    stat = LocalFileSource.stat
    monkeypatch.setattr(states, "READ_CHECK_SECONDS", 1.0)

    def hang_on_the_original(source: LocalFileSource, path: str):
        if path.startswith("2024"):
            released.wait(10)

        return stat(source, path)

    monkeypatch.setattr(LocalFileSource, "stat", hang_on_the_original)

    assert share.ask().from_entry_id == copy.id

    released.set()


def test_a_slow_file_gets_most_of_the_time(share: Share, monkeypatch: pytest.MonkeyPatch):
    copy = share.copy()
    share.path(copy).unlink()
    stat = LocalFileSource.stat
    monkeypatch.setattr(states, "READ_CHECK_SECONDS", 2.0)

    def wake_up_slowly(source: LocalFileSource, path: str):
        if path.startswith("2024"):
            time.sleep(1.2)

        return stat(source, path)

    monkeypatch.setattr(LocalFileSource, "stat", wake_up_slowly)

    assert share.ask().from_entry_id == share.entry.id


# ---------------------------------------------------------------- R7: a missing mount


@pytest.mark.parametrize("leftover", [None, ".DS_Store", "@eaDir/thumbnail"])
def test_a_live_look_never_says_gone(share: Share, leftover: str | None):
    share.path(share.entry).unlink()

    if leftover is not None:
        path = share.root / "Recordings" / "2024" / leftover
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    assert share.ask().reason == "cant_be_reached"


# ---------------------------------------------------------------- R8: a page takes a fixed number of queries


def _replaced_with_work(share: Share, count: int) -> list[UUID]:
    ids = []

    for number in range(count):
        entry = share.build.video(share.source, f"{RUN}/Replaced {number}.mp4")
        assert entry.content_id is not None
        share.db.add(PlaybackPosition(content_id=entry.content_id, position_ms=1000))
        content = share.build.content("video")
        share.build.replace(entry, content)
        share.build.describe_video(content.id)
        ids.append(entry.id)

    share.db.flush()

    return ids


def _count_queries(db: Session, ids: list[UUID]) -> int:
    statements: list[str] = []

    def note(*arguments: object) -> None:
        statements.append(str(arguments[2]))

    connection = db.connection()
    event.listen(connection, "before_cursor_execute", note)

    try:
        found = states.file_states(db, ids)
    finally:
        event.remove(connection, "before_cursor_execute", note)

    assert [status.label for status in found.values()] == ["file_changed"] * len(ids)

    return len(statements)


def test_a_page_of_replaced_files_takes_as_many_queries_as_one(share: Share):
    ids = _replaced_with_work(share, 50)

    assert _count_queries(share.db, ids[:1]) == _count_queries(share.db, ids)


def _bookmark(share: Share, content_id: UUID, **values: object) -> None:
    share.db.add(Bookmark(entry_id=share.entry.id, content_id=content_id, **values))


def _position(share: Share, content_id: UUID) -> None:
    share.db.add(PlaybackPosition(content_id=content_id, position_ms=1))


def _add_work(share: Share, work: str, old: UUID, new: UUID) -> None:
    """What the owner made, on the earlier version and sometimes on the current one too."""
    recording = share.build.recording(share.entry)

    match work:
        case "moment":
            share.db.add(Moment(recording_id=recording.id, content_id=old, start_ms=1, origin="owner"))
        case "page":
            _bookmark(share, old, page_number=2)
        case "page marked again":
            _bookmark(share, old, page_number=2)
            _bookmark(share, new, page_number=2)
        case "page with a note, marked again":
            _bookmark(share, old, page_number=2, note="kept")
            _bookmark(share, new, page_number=2)
        case "note on the file":
            share.db.add(Note(content_id=old, body="note"))
        case "position":
            _position(share, old)
        case "newer position":
            _position(share, old)
            _position(share, new)
        case "title":
            recording.title = "Mine"
        case "note on the recording":
            share.db.add(Note(recording_id=recording.id, body="note"))


WORK = [
    "nothing",
    "moment",
    "page",
    "page marked again",
    "page with a note, marked again",
    "note on the file",
    "position",
    "newer position",
    "title",
    "note on the recording",
]


@pytest.mark.parametrize("work", WORK)
def test_the_bulk_look_for_work_agrees_with_the_single_one(share: Share, work: str):
    old = share.content_id
    new = share.build.content("video")
    _add_work(share, work, old, new.id)
    share.build.replace(share.entry, new)
    share.db.flush()

    found = versions_with_work_left(share.db, [(old, new.id)])

    assert ((old, new.id) in found) == bool(left_on(share.db, old, new.id))


# ---------------------------------------------------------------- R9: a picture that is too large


@pytest.mark.parametrize("code", ["too_large", "too_slow", "stopped"])
def test_a_picture_that_is_too_large_is_not_unreadable(share: Share, code: str):
    picture = share.build.image(share.source, f"{RUN}/Huge.png")
    info = share.db.get_one(ImageInfo, picture.content_id)
    info.state = "failed"
    info.error_code = code

    assert share.status(picture).states == ()
