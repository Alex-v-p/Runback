from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest
from pydantic import BaseModel
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from runback import features
from runback.activity.service import OWNER
from runback.core.db import session_scope
from runback.jobs import service
from runback.jobs.contracts import JobHandler, PeriodicJob
from runback.jobs.models import Job, JobState, PeriodicSlot
from runback.jobs.periodic import enqueue_periodic_jobs
from runback.sources.models import Source

# So long that the clock does not pass the end of a slot during a test.
YEAR = timedelta(days=365)


class Scan(BaseModel):
    dataset: str


@pytest.fixture
def schedule(add_job_handler, monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Makes `test.scan` the only periodic job, for the datasets "2024" and "2025"."""
    add_job_handler(
        JobHandler(kind="test.scan", payload=Scan, resource="scan", run=lambda _context, _scan: None)
    )

    def set_schedule(interval: timedelta | None = YEAR, **options) -> None:
        periodic = PeriodicJob(
            kind="test.scan",
            interval=lambda _db: interval,
            payloads=lambda _db: {year: Scan(dataset=year) for year in ("2024", "2025")},
            **options,
        )
        monkeypatch.setattr(features, "PERIODIC_JOBS", [periodic])

    set_schedule()
    return set_schedule


def scans(db: Session, dataset: str = "2024") -> list[Job]:
    return list(db.scalars(select(Job).where(Job.payload["dataset"].astext == dataset).order_by(Job.id)))


def let_time_pass(db: Session, passed: timedelta = YEAR) -> None:
    """Moves the last slot and its jobs back, which is the same as waiting that long."""
    db.execute(update(PeriodicSlot).values(slot_start=PeriodicSlot.slot_start - passed))
    db.execute(update(Job).values(dedupe_key=Job.dedupe_key + " (earlier)"))
    db.flush()


def test_a_slot_starts_one_job_per_target_even_after_it_finished(db: Session, schedule, run_jobs):
    enqueue_periodic_jobs()
    assert run_jobs() == 2

    enqueue_periodic_jobs()
    assert run_jobs() == 0

    let_time_pass(db)
    enqueue_periodic_jobs()
    assert run_jobs() == 2


def test_missed_slots_are_not_made_up_for(db: Session, schedule, run_jobs):
    enqueue_periodic_jobs()
    run_jobs()

    let_time_pass(db, 5 * YEAR)
    enqueue_periodic_jobs()
    enqueue_periodic_jobs()

    assert run_jobs() == 2


@pytest.mark.parametrize("state", ["paused", "failed", "running"])
def test_an_unfinished_run_does_not_stop_the_next_slot(db: Session, schedule, state: JobState):
    enqueue_periodic_jobs()
    [first] = scans(db)
    first.state = state
    let_time_pass(db)

    enqueue_periodic_jobs()

    assert [scan.state for scan in scans(db)] == [state, "queued"]


def test_a_run_that_still_waits_is_not_queued_twice(db: Session, schedule):
    enqueue_periodic_jobs()
    let_time_pass(db)
    enqueue_periodic_jobs()

    assert len(scans(db)) == 1


@pytest.mark.parametrize("interval", [None, timedelta(0)])
def test_a_periodic_job_can_be_switched_off_and_on_again(db: Session, schedule, interval: timedelta | None):
    schedule(interval)
    enqueue_periodic_jobs()
    assert scans(db) == []

    schedule(YEAR)
    enqueue_periodic_jobs()
    assert len(scans(db)) == 1


def test_a_run_and_a_scan_the_owner_asks_for_exclude_each_other(db: Session, schedule):
    enqueue_periodic_jobs()
    [periodic] = scans(db)
    asked_for = service.enqueue(
        db,
        "test.scan",
        Scan(dataset="2024"),
        dedupe_key="scan now",
        requested_by=OWNER,
        target_type="dataset",
        target_id="2024",
    )

    assert periodic.exclusive_key is not None
    assert periodic.exclusive_key == asked_for.exclusive_key
    assert periodic.exclusive_key != scans(db, "2025")[0].exclusive_key


def test_a_run_can_carry_its_target_and_source(db: Session, schedule):
    source = Source(key="demo", display_name="Demo", root_path="demo", origin="demo")
    db.add(source)
    db.flush()

    schedule(target_type="dataset", source_of=lambda _db, _key: source.id)
    enqueue_periodic_jobs()
    [scan] = scans(db)

    assert (scan.source_id, scan.target_type, scan.target_id) == (source.id, "dataset", "2024")
    assert scan.requested_by == "app"


def test_one_broken_schedule_does_not_stop_the_others(db: Session, schedule, monkeypatch: pytest.MonkeyPatch):
    def fail(_db: Session) -> timedelta:
        raise RuntimeError("broken setting")

    broken = PeriodicJob(kind=f"test.{uuid4()}", interval=fail, payloads=lambda _db: {})
    monkeypatch.setattr(features, "PERIODIC_JOBS", [broken, *features.PERIODIC_JOBS])

    enqueue_periodic_jobs()

    assert len(scans(db)) == 1


def test_two_workers_start_one_job_per_slot(committed_database: Engine, schedule):
    with ThreadPoolExecutor(4) as workers:
        for result in [workers.submit(enqueue_periodic_jobs) for _ in range(8)]:
            result.result()

    with session_scope() as session:
        assert (len(scans(session)), len(scans(session, "2025"))) == (1, 1)
