"""A copy of the demo shares that a test may change, as the owner would on the NAS."""

import os
import shutil
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from runback import features
from runback.activity.models import ActivityEvent
from runback.core.config import get_settings
from runback.demo.service import build_demo_library
from runback.jobs.models import Job
from runback.library.models import Bookmark
from runback.sources import fingerprints
from runback.sources.models import Content, ContentMatch, Dataset, Entry, ScanRun, Source
from runback.sources.questions import confirm_question
from runback.sources.registration import register_demo_sources
from runback.sources.scan_requests import ScanRequest, request_scan
from tests.demo.volume import new_demo_volume

RECORDINGS = "Recordings"
ARCHIVE = "Recordings-Archive"

RUN_A = "Recordings/2024/Terraria/Run A"
SESSION_2 = f"{RUN_A}/Session 2.mp4"
SESSION_10 = f"{RUN_A}/Session 10.mp4"
MOBILE = f"{RUN_A}/Mobile/Session 10.mp4"
LOOKOUT = f"{RUN_A}/Images/Lookout.png"
RECOVERED = "MedalTVTerrariadotnet200102031425.recovered-20010405.mkv"

AN_HOUR = 3600


class Library:
    """The shares on disk, the database, and a worker in between. Paths start with the share name."""

    def __init__(self, db: Session, root: Path, run_jobs: Callable[[], int]) -> None:
        self.db = db
        self.root = root
        self.ready: list[tuple[UUID, UUID]] = []
        self._run_jobs = run_jobs

    # -------------------------------------------------------- the files

    def path(self, path: str) -> Path:
        return self.root / path

    def write(self, path: str, data: bytes, *, age: float = AN_HOUR) -> Path:
        file = self.path(path)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        self.set_age(path, age)

        return file

    def set_age(self, path: str, age: float) -> None:
        """Files from the last minutes count as still being written."""
        moment = time.time() - age
        os.utime(self.path(path), (moment, moment))

    def move(self, old: str, new: str) -> None:
        self.path(new).parent.mkdir(parents=True, exist_ok=True)
        self.path(old).rename(self.path(new))

    def copy(self, old: str, new: str) -> None:
        self.path(new).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.path(old), self.path(new))

    def copy_year(self, old: str, new: str) -> None:
        shutil.copytree(self.path(old), self.path(new))

    def swap(self, first: str, second: str) -> None:
        aside = self.root / "aside"
        self.path(first).rename(aside)
        self.path(second).rename(self.path(first))
        aside.rename(self.path(second))

    def delete(self, path: str) -> None:
        target = self.path(path)
        shutil.rmtree(target) if target.is_dir() else target.unlink()

    # -------------------------------------------------------- scanning

    def scan(self, *source_names: str) -> dict:
        request_scan(self.db, ScanRequest(source_ids=[self.source(name).id for name in source_names]))

        return self.work()

    def confirm(self, dataset: str) -> dict:
        confirm_question(self.db, self.run(dataset).id)

        return self.work()

    def work(self) -> dict:
        """Runs what waits and returns the result of the last scan."""
        self.db.commit()
        self._run_jobs()
        self.db.expire_all()
        job = self.db.scalars(
            select(Job).where(Job.finished_at.is_not(None)).order_by(Job.finished_at.desc()).limit(1)
        ).one()
        assert job.state == "succeeded", (job.error_code, job.error_detail)

        return job.result or {}

    # -------------------------------------------------------- what the app knows

    def source(self, name: str) -> Source:
        return self.db.scalars(select(Source).where(Source.root_path == name)).one()

    def dataset(self, path: str) -> Dataset:
        name, _, relative_path = path.partition("/")

        return self.db.scalars(
            select(Dataset).where(
                Dataset.source_id == self.source(name).id, Dataset.relative_path == relative_path
            )
        ).one()

    def run(self, dataset: str) -> ScanRun:
        """The latest scan of the dataset."""
        return self.db.scalars(
            select(ScanRun)
            .where(ScanRun.dataset_id == self.dataset(dataset).id)
            .order_by(ScanRun.id.desc())
            .limit(1)
        ).one()

    def detail(self, dataset: str) -> dict:
        return self.run(dataset).detail or {}

    def last_complete_scan(self, dataset: str) -> datetime:
        scanned_at = self.dataset(dataset).last_complete_scan_at
        assert scanned_at is not None

        return scanned_at

    def find(self, path: str, presence: str = "present") -> list[Entry]:
        name, _, relative_path = path.partition("/")

        return list(
            self.db.scalars(
                select(Entry).where(
                    Entry.source_id == self.source(name).id,
                    Entry.relative_path == relative_path,
                    Entry.presence == presence,
                )
            )
        )

    def entry(self, path: str) -> Entry:
        [entry] = self.find(path)

        return entry

    def entry_id(self, path: str) -> UUID:
        return self.entry(path).id

    def content_of(self, path: str) -> Content:
        content_id = self.entry(path).content_id
        assert content_id is not None

        return self.db.get_one(Content, content_id)

    def count(self, kind: str = "file", presence: str = "present") -> int:
        return (
            self.db.scalar(
                select(func.count())
                .select_from(Entry)
                .where(Entry.kind == kind, Entry.presence == presence, Entry.joined_into_id.is_(None))
            )
            or 0
        )

    def snapshot(self) -> set[tuple]:
        """Everything a scan may not touch when it is in doubt."""
        return {
            (entry.id, entry.relative_path, entry.presence, entry.content_id, entry.dataset_id)
            for entry in self.db.scalars(select(Entry))
        }

    def matches(self, reason: str, state: str = "suggested") -> list[ContentMatch]:
        return list(
            self.db.scalars(
                select(ContentMatch).where(ContentMatch.reason == reason, ContentMatch.state == state)
            )
        )

    def events(self, action: str) -> list[ActivityEvent]:
        return list(
            self.db.scalars(
                select(ActivityEvent)
                .where(ActivityEvent.action == action)
                .order_by(ActivityEvent.occurred_at, ActivityEvent.id)
            )
        )

    def changes(self, action: str) -> dict:
        """What the first event of this kind says about the change."""
        return self.events(action)[0].changes or {}

    def count_events(self) -> int:
        return self.db.scalar(select(func.count()).select_from(ActivityEvent)) or 0

    # -------------------------------------------------------- the owner

    def bookmark(self, path: str) -> Bookmark:
        """A bookmark on the whole file, so it follows the entry and not the bytes."""
        bookmark = Bookmark(entry_id=self.entry_id(path), title="Remember this")
        self.db.add(bookmark)
        self.db.flush()

        return bookmark


@pytest.fixture
def shares(db: Session, stores: Path, run_jobs, monkeypatch: pytest.MonkeyPatch) -> Library:
    """Both demo shares, registered but not scanned. Every file is an hour old."""
    root = stores / "sources"
    settings = get_settings()
    build_demo_library(new_demo_volume(root), settings.demo_fixtures_dir, "mixed-smb")
    library = Library(db, root, run_jobs)

    for file in root.rglob("*"):
        if file.is_file():
            library.set_age(str(file.relative_to(root)), AN_HOUR)

    def remember(_db: Session, content: Content, entry: Entry) -> None:
        library.ready.append((content.id, entry.id))

    monkeypatch.setattr(features, "CONTENT_LISTENERS", [remember])
    register_demo_sources(db, settings)
    db.flush()

    return library


@pytest.fixture
def library(shares: Library) -> Library:
    """Both demo shares after a first complete scan."""
    shares.scan()
    shares.ready.clear()

    return shares


def count_as_large(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every demo video is then too large to read completely."""
    monkeypatch.setattr(fingerprints, "FULL_LIMIT_BYTES", 1000)
    monkeypatch.setattr(fingerprints, "SAMPLE_BYTES", 64)


@pytest.fixture
def big_library(shares: Library, monkeypatch: pytest.MonkeyPatch) -> Library:
    count_as_large(monkeypatch)
    shares.scan()
    shares.ready.clear()

    return shares


@pytest.fixture(params=["read completely", "sampled"])
def either_library(
    request: pytest.FixtureRequest, shares: Library, monkeypatch: pytest.MonkeyPatch
) -> Library:
    """The test runs twice: with files that are compared in full, and with large ones."""
    if request.param == "sampled":
        count_as_large(monkeypatch)

    shares.scan()
    shares.ready.clear()

    return shares
