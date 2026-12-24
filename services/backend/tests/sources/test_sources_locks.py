"""Needs real connections: with one shared connection every lock is free."""

from pathlib import Path

import pytest
from sqlalchemy import Engine, select

from runback import features
from runback.core.config import get_settings
from runback.core.db import session_scope
from runback.core.errors import Conflict
from runback.demo.service import build_demo_library
from runback.jobs.leases import ClaimedJob, claim_next
from runback.jobs.models import Job
from runback.sources import scan
from runback.sources.locks import require_no_scan, scan_lock
from runback.sources.models import Dataset, ScanRun
from runback.sources.registration import register_demo_sources
from runback.sources.scan_requests import SCAN_KIND, ScanRequest, request_scan
from runback.worker.loop import LEASE, WorkerLoop
from tests.demo.volume import new_demo_volume


class Waited(Exception):
    pass


def stop_waiting() -> None:
    raise Waited


def test_a_second_scan_waits_for_the_first(committed_database):
    with scan_lock(stop_waiting):
        with pytest.raises(Waited), scan_lock(stop_waiting):
            pass

        with pytest.raises(Conflict), session_scope() as db:
            require_no_scan(db)

    with scan_lock(stop_waiting):
        pass


def test_a_scan_waits_for_a_decision_that_is_being_saved(committed_database):
    with session_scope() as db:
        require_no_scan(db)

        with pytest.raises(Waited), scan_lock(stop_waiting):
            pass

    with scan_lock(stop_waiting):
        pass


def test_two_scans_of_one_dataset_never_run_together(
    committed_database: Engine, stores: Path, monkeypatch: pytest.MonkeyPatch
):
    settings = get_settings()
    build_demo_library(new_demo_volume(stores / "sources"), settings.demo_fixtures_dir, "mixed-smb")
    monkeypatch.setattr(features, "CONTENT_LISTENERS", [])
    first, second = (
        WorkerLoop(name=name, resources=["scan"], scratch_root=stores / "scratch")
        for name in ("first", "second")
    )

    with session_scope() as db:
        register_demo_sources(db, settings)
        request_scan(db, ScanRequest())

    assert first.run_once()

    with session_scope() as db:
        year = db.scalars(select(Dataset).where(Dataset.relative_path == "2024")).first()
        assert year is not None
        year_id = year.id
        # Asked for in two ways, so these are two jobs that both cover the year.
        request_scan(db, ScanRequest(dataset_ids=[year_id]))
        request_scan(db, ScanRequest())

    real_run = scan._Scan.run
    found_by_second_worker: list[ClaimedJob | None] = []

    def run_while_another_worker_looks(running: scan._Scan):
        if not found_by_second_worker:
            # Only claims: running the job would wait for ever for the lock that this thread holds.
            with session_scope() as db:
                claimed = claim_next(db, worker="second", resources=["scan"], lease=LEASE)

            found_by_second_worker.append(claimed)

        return real_run(running)

    monkeypatch.setattr(scan._Scan, "run", run_while_another_worker_looks)

    assert first.run_once()
    assert found_by_second_worker == [None]
    assert second.run_once()

    with session_scope() as db:
        assert set(db.scalars(select(Job.state).where(Job.kind == SCAN_KIND))) == {"succeeded"}
        runs = db.scalars(select(ScanRun.state).where(ScanRun.dataset_id == year_id))
        assert runs.all() == ["complete"] * 3
