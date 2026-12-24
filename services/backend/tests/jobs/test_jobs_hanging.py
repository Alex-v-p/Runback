"""Work that is busy without a word, and work that hangs."""

import io
import threading
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import BaseModel
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from runback.activity.service import APP, OWNER
from runback.core.db import session_scope
from runback.jobs import hanging, leases, runner, service, watch
from runback.jobs.answering import sources_answer
from runback.jobs.contracts import JobContext, JobHandler
from runback.jobs.leases import ClaimedJob, claim_next
from runback.jobs.models import Job, JobAttempt
from runback.jobs.runner import run_claimed_job
from runback.jobs.watch import Measured, Usage, Watch
from runback.sources.models import Source

LEASE = timedelta(seconds=30)
PATIENCE_SECONDS = 10


class Work(BaseModel):
    number: int = 1


def add_source(db: Session, key: str) -> Source:
    source = Source(key=key, display_name=key, root_path=key, origin="configured", health="healthy")
    db.add(source)
    db.flush()

    return source


# ---------------------------------------------------------------- measuring


class FakeWork:
    """A clock and a meter that the test moves."""

    def __init__(self) -> None:
        self.now = 0.0
        self.measured = Measured()
        self.watch = Watch(lambda: self.measured, lambda: self.now)

    def pass_time(self, minutes: float) -> None:
        for _ in range(round(minutes * 3)):
            self.now += 20
            self.watch.look()


def test_a_copy_that_moves_bytes_is_never_silent():
    work = FakeWork()

    for minute in range(1, 600):
        work.measured = Measured(own=Usage(moved_bytes=minute * 60 * 1024**2))
        work.pass_time(1)

    assert work.watch.silent_seconds < 60


def test_a_tool_that_only_writes_to_its_log_is_silent():
    work = FakeWork()

    for minute in range(20):
        # It wakes up twice a second to write one line, and the job asks how it is doing.
        work.measured = Measured(tools={7: Usage(moved_bytes=minute * 12_000, cpu_seconds=minute * 0.003)})
        work.watch.sign()
        work.pass_time(1)

    assert work.watch.silent_seconds >= 15 * 60


def test_a_tool_that_reads_slowly_is_not_silent():
    work = FakeWork()

    for minute in range(60):
        work.measured = Measured(tools={7: Usage(moved_bytes=minute * 300_000)})
        work.pass_time(1)

    assert work.watch.silent_seconds < 5 * 60


def test_a_computer_that_slept_did_not_hang():
    work = FakeWork()

    work.now += 8 * 3600
    work.watch.look()

    assert work.watch.silent_seconds <= watch.LONGEST_STEP_SECONDS


def test_this_thread_and_its_tools_can_be_measured():
    import subprocess

    measure = watch.meter_of_this_thread()
    before = measure()
    Path("/dev/null").write_bytes(b"x" * 2 * 1024**2)

    with subprocess.Popen(["sleep", "5"]) as tool:
        assert list(measure().tools) == [tool.pid]
        tool.kill()

    assert measure().own.is_well_past(before.own)
    assert measure().tools == {}


def test_copying_gives_a_sign_for_every_block(tmp_path: Path):
    signs = Watch(Measured)
    watch.watch_this_thread(signs)
    content = b"x" * (3 * watch.COPY_BLOCK_BYTES + 1)

    try:
        with (tmp_path / "copy").open("wb") as copy:
            watch.copy_with_signs(io.BytesIO(content), copy)
    finally:
        watch.watch_this_thread(None)

    assert (tmp_path / "copy").read_bytes() == content
    assert signs._signs == 4


# ---------------------------------------------------------------- one job


@pytest.fixture
def quick_verdict(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "STALLED_AFTER", timedelta(seconds=0.4))


def start(add_job_handler, run: Callable, lease: timedelta) -> ClaimedJob:
    add_job_handler(JobHandler(kind="test.work", payload=Work, resource="cpu", run=run))

    with session_scope() as session:
        service.enqueue(session, "test.work", Work(), dedupe_key="one", requested_by=OWNER)

    with session_scope() as session:
        claimed = claim_next(session, worker="test", resources=["cpu"], lease=lease)

    assert claimed

    return claimed


def test_a_long_transaction_that_keeps_working_is_not_taken_for_hanging(
    committed_database: Engine, add_job_handler, quick_verdict, tmp_path: Path
):
    def work(context: JobContext, _work: Work) -> None:
        with context.db() as db:
            for _ in range(24):
                db.execute(select(1))
                time.sleep(0.05)

    lease = timedelta(seconds=0.3)
    run_claimed_job(start(add_job_handler, work, lease), scratch_root=tmp_path, lease=lease)

    with session_scope() as session:
        assert session.scalars(select(Job.state)).one() == "succeeded"


def test_one_long_statement_is_not_taken_for_hanging(
    committed_database: Engine, add_job_handler, quick_verdict, tmp_path: Path
):
    def work(context: JobContext, _work: Work) -> None:
        from sqlalchemy import func

        with context.db() as db:
            db.execute(select(func.pg_sleep(1.2)))

    lease = timedelta(seconds=0.3)
    run_claimed_job(start(add_job_handler, work, lease), scratch_root=tmp_path, lease=lease)

    with session_scope() as session:
        assert session.scalars(select(Job.state)).one() == "succeeded"


def test_a_handler_that_hangs_is_noticed_after_its_lease_was_lost(
    committed_database: Engine, add_job_handler, quick_verdict, tmp_path: Path
):
    noticed = threading.Event()
    was_noticed: list[bool] = []

    def hang(_context: JobContext, _work: Work) -> None:
        with session_scope() as session:
            session.execute(update(Job).values(state="queued", lease_token=None))
            session.execute(update(JobAttempt).values(outcome="lost"))

        was_noticed.append(noticed.wait(3))

    lease = timedelta(seconds=0.3)
    claimed = start(add_job_handler, hang, lease)
    run_claimed_job(claimed, scratch_root=tmp_path, lease=lease, on_stalled=lambda *_held: noticed.set())

    assert was_noticed == [True]


# ---------------------------------------------------------------- a source that does not answer


@pytest.fixture
def handler(add_job_handler) -> None:
    for kind, tries in (("test.work", 3), ("test.once", 1)):
        add_job_handler(
            JobHandler(
                kind=kind, payload=Work, resource="cpu", run=lambda _context, _work: None, max_attempts=tries
            )
        )


def add_job(db: Session, source: Source, key: str, kind: str = "test.work") -> Job:
    job = service.enqueue(db, kind, Work(), dedupe_key=key, requested_by=APP, source_id=source.id)
    db.commit()

    return job


def claim(db: Session) -> ClaimedJob | None:
    claimed = claim_next(db, worker="test", resources=["cpu"], lease=LEASE)
    db.commit()

    return claimed


def stall(db: Session, job: Job, *, source_answers: bool = False) -> bool:
    db.execute(update(Job).where(Job.id == job.id).values(run_after=None))
    claimed = claim(db)
    assert claimed and claimed.id == job.id
    is_held = leases.finish_stalled(db, claimed, source_answers=source_answers).is_held
    db.commit()
    db.refresh(job)

    return is_held


def test_only_the_work_of_that_source_waits(db: Session, handler):
    hanging_source, other_source = add_source(db, "hanging"), add_source(db, "other")
    job = add_job(db, hanging_source, "a")

    assert stall(db, job)

    assert (job.state, job.waiting_reason) == ("queued", "source_not_answering")
    tries = job.max_attempts - job.attempts
    assert tries == 3
    # However often it looks, it costs no try and adds no attempt.
    attempts = len(service.attempts_of(db, job.id))
    assert stall(db, job)
    assert job.max_attempts - job.attempts == tries
    assert len(service.attempts_of(db, job.id)) == attempts

    add_job(db, hanging_source, "b")
    elsewhere = add_job(db, other_source, "c")
    claimed = claim(db)
    assert claimed and claimed.id == elsewhere.id
    assert claim(db) is None


def test_one_job_looks_and_the_others_follow_when_the_source_answers(db: Session, handler):
    source = add_source(db, "hanging")
    job = add_job(db, source, "a")
    other = add_job(db, source, "b")

    for _ in range(3):
        db.execute(update(Job).where(Job.id == other.id).values(priority=999))
        stall(db, job)

    db.refresh(other)
    assert other.waiting_reason == "source_not_answering"

    db.execute(update(Job).values(run_after=None))
    looking = claim(db)
    assert looking and looking.is_trying_source
    assert claim(db) is None

    # It is not done yet, but it gets on.
    leases.source_answers(db, looking)
    db.commit()

    following = claim(db)
    assert following and following.id == other.id


def test_work_of_a_removed_source_does_not_wait_for_a_thread_that_hangs(db: Session, handler):
    source = add_source(db, "hanging")
    job = add_job(db, source, "a")

    for _ in range(3):
        stall(db, job)

    hanging.still_hangs(db, job.id)
    db.refresh(job)
    assert job.waiting_reason == "source_not_answering"

    source.enabled = False
    db.flush()
    hanging.still_hangs(db, job.id)
    db.refresh(job)
    assert job.run_after is None


def test_the_owner_can_make_it_look_right_now(db: Session, handler):
    source = add_source(db, "hanging")
    job = add_job(db, source, "a")

    for _ in range(3):
        stall(db, job)

    service.retry(db, job.id)
    hanging.still_hangs(db, job.id)
    db.commit()

    claimed = claim(db)
    assert claimed and claimed.is_trying_source


def test_a_source_is_asked_with_a_time_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    (tmp_path / "there").mkdir()

    assert sources_answer(tmp_path, [])
    assert sources_answer(tmp_path, ["there"])
    assert not sources_answer(tmp_path, ["there", "gone"])
    assert not sources_answer(tmp_path, ["there"], limit=0)


def test_a_file_that_hangs_on_a_source_that_answers_only_costs_itself(
    committed_database: Engine, add_job_handler, quick_verdict, stores: Path, tmp_path: Path
):
    """With the real question to the folder of the source."""
    noticed: list[leases.Stall] = []
    given_up = threading.Event()

    def note(stall: leases.Stall) -> None:
        noticed.append(stall)
        given_up.set()

    def hang(_context: JobContext, _work: Work) -> None:
        assert given_up.wait(PATIENCE_SECONDS * 3)

    lease = timedelta(seconds=30)
    add_job_handler(JobHandler(kind="test.work", payload=Work, resource="cpu", run=hang))

    for name, is_there in (("there", True), ("gone", False)):
        given_up.clear()

        if is_there:
            (stores / "sources" / name).mkdir()

        with session_scope() as session:
            source = add_source(session, name)
            service.enqueue(
                session, "test.work", Work(), dedupe_key=name, requested_by=OWNER, source_id=source.id
            )

        with session_scope() as session:
            claimed = claim_next(session, worker="test", resources=["cpu"], lease=lease)

        assert claimed
        # The lease is long, but the watch looks often.
        run_claimed_job(claimed, scratch_root=tmp_path, lease=timedelta(seconds=3), on_stalled=note)

        with session_scope() as session:
            job = session.get_one(Job, claimed.id)
            assert (job.error_code, job.max_attempts - job.attempts) == ("stalled", 2 if is_there else 3)

    assert [stall.is_held for stall in noticed] == [False, True]
