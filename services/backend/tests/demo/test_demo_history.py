"""The history and the stopped check, against a scanned demo library in a database."""

from collections import Counter
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.core.config import get_settings
from runback.demo import history
from runback.demo.database import require_demo_database
from runback.demo.proof import DemoRefused
from runback.demo.service import build_demo_library
from runback.sources.registration import register_demo_sources
from runback.sources.scan_requests import ScanRequest, request_scan
from tests.demo.volume import new_demo_volume


@pytest.fixture
def scanned(db: Session, stores: Path, run_jobs) -> Session:
    settings = get_settings()
    build_demo_library(new_demo_volume(stores / "sources"), settings.demo_fixtures_dir, "mixed-smb")
    register_demo_sources(db, settings)
    request_scan(db, ScanRequest())
    db.commit()
    run_jobs()

    return db


def actions(db: Session) -> Counter:
    return Counter(db.scalars(select(ActivityEvent.action)))


def test_the_history_is_made_once_through_the_services(scanned: Session):
    made = history.make_history(scanned)

    assert made is not None
    assert min(made.started, made.bookmarks, made.notes, made.corrections, made.undone) > 0

    after_first_run = actions(scanned)
    assert {"note.added", "bookmark.added", "game.corrected"} <= set(after_first_run)

    assert history.make_history(scanned) is None
    assert actions(scanned) == after_first_run


def test_the_history_waits_until_the_check_is_done(db: Session, stores: Path):
    request_scan(db, ScanRequest())

    with pytest.raises(DemoRefused):
        history.make_history(db)


def test_a_real_database_is_refused(db: Session, monkeypatch: pytest.MonkeyPatch):
    require_demo_database(db)
    monkeypatch.setenv("RUNBACK_MODE", "real")
    get_settings.cache_clear()

    with pytest.raises(DemoRefused):
        require_demo_database(db)


def test_a_demo_command_refuses_without_the_marker(stores: Path):
    assert history.main() == 1
