"""Stopping a check needs a second process at work, so real commits."""

import threading
from pathlib import Path

from sqlalchemy import Engine, select

from runback.core.config import get_settings
from runback.core.db import session_scope
from runback.demo import states
from runback.demo.service import build_demo_library
from runback.sources.models import ScanRun
from runback.sources.registration import register_demo_sources
from runback.worker.loop import WorkerLoop
from tests.demo.volume import new_demo_volume


def test_a_check_is_stopped_halfway(committed_database: Engine, stores: Path):
    settings = get_settings()
    build_demo_library(new_demo_volume(stores / "sources"), settings.demo_fixtures_dir, "mixed-smb")

    with session_scope() as db:
        register_demo_sources(db, settings)

    finished = threading.Event()
    worker = WorkerLoop(name="demo-test", resources=["scan"], scratch_root=stores / "scratch")

    def work() -> None:
        while not finished.is_set():
            if not worker.run_once():
                finished.wait(0.01)

    thread = threading.Thread(target=work)
    thread.start()

    try:
        stopped = states.stop_check()
    finally:
        finished.set()
        thread.join()

    with session_scope() as db:
        run_states = set(db.scalars(select(ScanRun.state)))

    assert stopped
    assert run_states == {"cancelled"}
