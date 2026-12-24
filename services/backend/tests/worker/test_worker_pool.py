"""A whole worker: several slots, upkeep, stopping. Needs real commits, because each slot is a thread."""

import multiprocessing
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import BaseModel
from sqlalchemy import Engine, create_engine, select
from sqlalchemy.exc import OperationalError

from runback import features
from runback.activity.service import OWNER
from runback.core.config import JobResource, get_settings
from runback.core.db import configure_database, session_scope
from runback.jobs import runner, service
from runback.jobs.contracts import JobContext, JobHandler, PeriodicJob, RetryableJobError
from runback.jobs.leases import Stall, claim_next
from runback.jobs.models import Job, JobAttempt, JobCheckpoint
from runback.sources.locks import scan_lock
from runback.worker import __main__ as worker_process
from runback.worker import loop
from runback.worker.health import is_alive
from runback.worker.loop import LostSlot, Worker

PATIENCE_SECONDS = 20


class Work(BaseModel):
    number: int = 0


@pytest.fixture(autouse=True)
def quick_polling(committed_database: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(loop, "IDLE_WAIT_SECONDS", 0.05)


@pytest.fixture(autouse=True)
def only_the_jobs_of_the_test(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the regular work of the features, such as scans, which every worker starts by itself."""
    monkeypatch.setattr(features, "PERIODIC_JOBS", [])


@pytest.fixture
def start_worker(stores: Path, tmp_path: Path) -> Iterator[Callable[..., threading.Event]]:
    """Starts a worker in a thread and returns the event that stops it."""
    running: list[tuple[threading.Event, threading.Thread]] = []

    def start(concurrency: dict[JobResource, int], **options) -> threading.Event:
        stop = threading.Event()
        worker = Worker(
            name=f"worker-{len(running)}",
            concurrency=concurrency,
            scratch_root=stores / "scratch",
            stop=stop,
            upkeep_seconds=0.05,
            heartbeat_file=tmp_path / f"heartbeat-{len(running)}",
            **options,
        )
        thread = threading.Thread(target=worker.run)
        thread.start()
        running.append((stop, thread))

        return stop

    yield start

    for stop, _ in running:
        stop.set()

    for _, thread in running:
        thread.join(PATIENCE_SECONDS)
        assert not thread.is_alive()


def wait_until(condition: Callable[[], bool]) -> None:
    give_up_at = time.monotonic() + PATIENCE_SECONDS

    while not condition():
        assert time.monotonic() < give_up_at, "It did not happen in time"
        time.sleep(0.02)


def add_jobs(kind: str, count: int) -> None:
    with session_scope() as session:
        for number in range(count):
            service.enqueue(session, kind, Work(number=number), dedupe_key=str(number), requested_by=OWNER)


def states(kind: str) -> Counter[str]:
    with session_scope() as session:
        return Counter(session.scalars(select(Job.state).where(Job.kind == kind)))


def test_two_workers_run_every_job_once(add_job_handler, start_worker):
    ran: list[int] = []
    add_job_handler(
        JobHandler(
            kind="test.work",
            payload=Work,
            resource="cpu",
            run=lambda _context, work: ran.append(work.number),
        )
    )
    add_jobs("test.work", 50)

    for _ in range(2):
        start_worker({"cpu": 2})

    wait_until(lambda: states("test.work") == {"succeeded": 50})
    assert sorted(ran) == list(range(50))


def test_each_resource_class_has_its_own_limit(add_job_handler, start_worker):
    running: Counter[str] = Counter()
    most_at_once: Counter[str] = Counter()
    lock = threading.Lock()
    both_full = threading.Barrier(3)

    def handler(kind: str, resource: JobResource) -> JobHandler:
        def work(_context: JobContext, _work: Work) -> None:
            with lock:
                running[resource] += 1
                most_at_once[resource] = max(most_at_once[resource], running[resource])

            # Passes only while three jobs run together: two of one class and one of the other.
            both_full.wait(PATIENCE_SECONDS)

            with lock:
                running[resource] -= 1

        return JobHandler(kind=kind, payload=Work, resource=resource, run=work)

    add_job_handler(handler("test.media", "media"))
    add_job_handler(handler("test.scan", "scan"))
    add_jobs("test.media", 4)
    add_jobs("test.scan", 2)

    start_worker({"media": 2, "scan": 1, "render": 0})

    wait_until(lambda: states("test.media") + states("test.scan") == {"succeeded": 6})
    assert most_at_once == {"media": 2, "scan": 1}


def test_a_job_that_keeps_failing_does_not_block_the_others(add_job_handler, start_worker):
    def fail(_context: JobContext, _work: Work) -> None:
        raise RetryableJobError("busy", "Busy.", timedelta(milliseconds=1))

    add_job_handler(JobHandler(kind="test.failing", payload=Work, resource="cpu", run=fail))
    add_job_handler(
        JobHandler(kind="test.work", payload=Work, resource="cpu", run=lambda _context, _work: None)
    )
    add_jobs("test.failing", 3)
    add_jobs("test.work", 3)

    start_worker({"cpu": 1})

    wait_until(lambda: states("test.work") == {"succeeded": 3} and states("test.failing") == {"failed": 3})


def test_a_stopping_worker_queues_a_job_that_does_not_react(add_job_handler, start_worker):
    started = threading.Event()
    released = threading.Event()
    save_failed = threading.Event()

    def work(context: JobContext, _work: Work) -> None:
        started.set()
        released.wait(PATIENCE_SECONDS)

        try:
            context.checkpoint("late", {})
        except Exception:
            save_failed.set()
            raise

    add_job_handler(JobHandler(kind="test.work", payload=Work, resource="cpu", run=work))
    add_jobs("test.work", 1)

    stop = start_worker({"cpu": 1}, stop_grace=timedelta(seconds=0.1))
    assert started.wait(PATIENCE_SECONDS)
    stop.set()
    wait_until(lambda: states("test.work") == {"queued": 1})

    with session_scope() as session:
        job = session.scalars(select(Job)).one()
        assert job.max_attempts - job.attempts == 3
        assert session.scalars(select(JobAttempt.outcome)).all() == ["interrupted"]

    released.set()
    assert save_failed.wait(PATIENCE_SECONDS)


def test_a_worker_starts_periodic_jobs_and_shows_it_is_alive(
    add_job_handler, start_worker, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    add_job_handler(
        JobHandler(kind="test.scan", payload=Work, resource="scan", run=lambda _context, _work: None)
    )
    periodic = PeriodicJob(
        kind="test.scan", interval=lambda _db: timedelta(days=1), payloads=lambda _db: {"one": Work()}
    )
    monkeypatch.setattr(features, "PERIODIC_JOBS", [periodic])
    heartbeat = tmp_path / "heartbeat-0"
    assert not is_alive(heartbeat)

    start_worker({"scan": 1})

    wait_until(lambda: states("test.scan") == {"succeeded": 1} and is_alive(heartbeat))
    assert not is_alive(heartbeat, longest_silence=timedelta(seconds=-1))


def test_a_worker_without_a_database_is_not_reported_as_alive(
    start_worker, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    tried = threading.Event()

    def fail(_session) -> int:
        tried.set()
        raise OperationalError("SELECT", {}, Exception("no database"))

    monkeypatch.setattr(loop, "recover_lost_jobs", fail)
    stop = start_worker({})

    assert tried.wait(PATIENCE_SECONDS)
    stop.set()
    assert not is_alive(tmp_path / "heartbeat-0")


def test_the_tables_a_job_refers_to_are_known_before_the_first_claim():
    # In a process of its own: here, other tests have loaded every feature already.
    script = """
import runback.worker.loop
from runback.jobs.models import Job

for key in Job.__table__.foreign_keys:
    key.column
"""

    fresh_process = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)

    assert fresh_process.returncode == 0, fresh_process.stderr


def test_a_worker_waits_for_a_database_that_is_down_at_the_start(monkeypatch: pytest.MonkeyPatch):
    real_scope = session_scope
    failures = iter([True, True])

    @contextmanager
    def scope_that_fails_twice():
        if next(failures, False):
            raise OperationalError("SELECT", {}, Exception("no database"))

        with real_scope() as session:
            yield session

    monkeypatch.setattr(worker_process, "session_scope", scope_that_fails_twice)
    monkeypatch.setattr(worker_process, "DATABASE_WAIT_SECONDS", 0)

    assert worker_process.prepare_database(get_settings(), threading.Event())
    assert next(failures, None) is None


def test_a_worker_knows_every_table_before_it_takes_a_job():
    # In a new process: this one has loaded all features already.
    code = (
        "import runback.worker.__main__\n"
        "from runback.jobs.models import Job\n"
        "assert Job.__table__.c.source_id.references(Job.metadata.tables['source'].c.id)\n"
    )

    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr


def run_worker_process(database_url: str, scratch_root: Path, lease: timedelta) -> None:
    # Connections cannot be shared with the process this one was forked from.
    configure_database(create_engine(database_url))
    Worker(
        name="killed",
        concurrency={"cpu": 1},
        scratch_root=scratch_root,
        stop=threading.Event(),
        lease=lease,
        heartbeat_file=scratch_root / "heartbeat",
    ).run()


def test_the_scratch_files_of_a_lost_job_that_was_cancelled_are_removed(
    add_job_handler, start_worker, stores: Path
):
    add_job_handler(
        JobHandler(kind="test.work", payload=Work, resource="cpu", run=lambda _context, _work: None)
    )
    add_jobs("test.work", 1)

    with session_scope() as session:
        lost = claim_next(session, worker="killed", resources=["cpu"], lease=timedelta(seconds=-1))
        assert lost
        service.request_cancel(session, lost.id)

    folder = stores / "scratch" / f"{lost.id}_{lost.lease_token}"
    folder.mkdir()

    # Serves no "cpu" work, so no new attempt cleans up either.
    start_worker({})

    wait_until(lambda: states("test.work") == {"cancelled": 1} and not folder.exists())


def test_a_killed_worker_loses_no_finished_parts(add_job_handler, start_worker, stores: Path, tmp_path: Path):
    parts = tmp_path / "parts"
    parts.touch()
    first_worker_waits = multiprocessing.get_context("fork").Event()

    def work(context: JobContext, _work: Work) -> None:
        for part in range(1, 11):
            if context.load_checkpoint(f"part-{part}") is not None:
                continue

            if part == 5 and not first_worker_waits.is_set():
                (context.scratch_dir / "half").touch()
                first_worker_waits.set()
                time.sleep(PATIENCE_SECONDS)

            with parts.open("a") as file:
                file.write(f"{part}\n")

            context.checkpoint(f"part-{part}", {})

    add_job_handler(JobHandler(kind="test.work", payload=Work, resource="cpu", run=work))
    add_jobs("test.work", 1)

    lease = timedelta(seconds=1)
    url = get_settings().database_url.get_secret_value()
    process = multiprocessing.get_context("fork").Process(
        target=run_worker_process, args=(url, stores / "scratch", lease)
    )
    process.start()
    assert first_worker_waits.wait(PATIENCE_SECONDS)
    process.kill()
    process.join()

    start_worker({"cpu": 1}, lease=lease)
    wait_until(lambda: states("test.work") == {"succeeded": 1})

    assert parts.read_text().split() == [str(part) for part in range(1, 11)]
    assert not list((stores / "scratch").glob("*_*"))

    with session_scope() as session:
        assert len(session.scalars(select(JobCheckpoint)).all()) == 10
        outcomes = select(JobAttempt.outcome).order_by(JobAttempt.number)
        assert session.scalars(outcomes).all() == ["lost", "succeeded"]


def test_a_hanging_share_only_costs_its_own_job(
    add_job_handler, start_worker, monkeypatch: pytest.MonkeyPatch
):
    """The hanging job even holds the lock of the scans, which another scan needs."""
    monkeypatch.setattr(runner, "STALLED_AFTER", timedelta(seconds=0.5))
    share_answers = threading.Event()
    scanned = threading.Event()

    def scan(context: JobContext, work: Work) -> None:
        def wait() -> None:
            context.check_stop()
            time.sleep(0.05)

        with scan_lock(wait):
            if work.number == 0:
                share_answers.wait(PATIENCE_SECONDS * 2)

        scanned.set()

    def convert(context: JobContext, _work: Work) -> None:
        while not scanned.is_set():
            context.check_stop()
            time.sleep(0.05)

    add_job_handler(JobHandler(kind="test.scan", payload=Work, resource="scan", run=scan))
    add_job_handler(JobHandler(kind="test.convert", payload=Work, resource="render", run=convert))
    add_jobs("test.scan", 2)
    add_jobs("test.convert", 1)

    stop = start_worker({"scan": 1, "render": 1}, lease=timedelta(seconds=0.6))

    try:
        wait_until(lambda: states("test.convert") == {"succeeded": 1})
        assert states("test.scan") == {"queued": 1, "succeeded": 1}
        assert not stop.is_set()

        with session_scope() as session:
            converted = session.scalars(select(Job).where(Job.kind == "test.convert")).one()
            assert converted.attempts == 1
    finally:
        share_answers.set()


def test_a_worker_only_restarts_for_a_hanging_thread_when_nothing_else_runs(
    add_job_handler, stores: Path, monkeypatch: pytest.MonkeyPatch
):
    add_job_handler(
        JobHandler(kind="test.work", payload=Work, resource="cpu", run=lambda _context, _work: None)
    )
    add_jobs("test.work", 1)

    with session_scope() as session:
        claimed = claim_next(session, worker="test", resources=["cpu"], lease=timedelta(minutes=1))

    assert claimed
    worker = Worker(
        name="worker", concurrency={"cpu": 1}, scratch_root=stores / "scratch", stop=threading.Event()
    )
    [slot] = worker._slots
    long_ago = time.monotonic() - 3600
    first_time = Stall(is_held=False, happens_often=False)

    worker._hanging = [LostSlot(slot, claimed, Stall(is_held=True, happens_often=False), since=long_ago)]
    assert not worker._must_restart()

    worker._hanging = [LostSlot(slot, claimed, first_time)]
    assert not worker._must_restart()

    worker._hanging = [LostSlot(slot, claimed, first_time, since=long_ago)]
    assert worker._must_restart()

    worker._hanging = [LostSlot(slot, claimed, Stall(is_held=False, happens_often=True), since=long_ago)]
    assert not worker._must_restart()

    worker._hanging = [LostSlot(slot, claimed, first_time, since=long_ago)]
    slot._current = claimed
    assert not worker._must_restart()


def test_after_an_outage_running_workers_first_renew_their_leases(
    stores: Path, monkeypatch: pytest.MonkeyPatch
):
    worker = Worker(name="worker", concurrency={}, scratch_root=stores / "scratch", stop=threading.Event())
    assert worker._may_take_lost_jobs()

    def no_database():
        raise OperationalError(None, None, Exception("no database"))

    with monkeypatch.context() as patch:
        patch.setattr(loop, "session_scope", no_database)

        with pytest.raises(OperationalError):
            worker._check_database()

    assert not worker._may_take_lost_jobs()
    worker._check_database()
    assert not worker._may_take_lost_jobs()

    now = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: now + 61)
    assert worker._may_take_lost_jobs()
