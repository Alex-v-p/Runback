"""Two workers and one job. Needs real commits, because the workers use their own connections."""

import threading
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import BaseModel
from sqlalchemy import Engine, func, select, update
from sqlalchemy.exc import OperationalError

from runback.activity.service import APP, OWNER
from runback.core.db import session_scope
from runback.core.errors import Conflict
from runback.core.models import AppSetting
from runback.jobs import runner, service
from runback.jobs.contracts import JobHandler, LeaseLost
from runback.jobs.leases import (
    ClaimedJob,
    claim_next,
    finish_failed,
    finish_stopped,
    finish_succeeded,
    recover_lost_jobs,
)
from runback.jobs.models import Job, JobAttempt
from runback.jobs.runner import LeasedJobContext, remove_abandoned_scratch, run_claimed_job

EXPIRED = timedelta(seconds=-1)
LONG = timedelta(minutes=5)


class Work(BaseModel):
    pass


@pytest.fixture(autouse=True)
def queued_job(committed_database: Engine, add_job_handler) -> None:
    add_job_handler(
        JobHandler(
            kind="test.work", payload=Work, resource="cpu", run=lambda _context, _work: None, max_attempts=2
        )
    )

    with session_scope() as session:
        service.enqueue(
            session,
            "test.work",
            Work(),
            dedupe_key="one",
            requested_by=OWNER,
            target_type="entry",
            target_id="1",
        )


def claim(worker: str, lease: timedelta) -> ClaimedJob | None:
    with session_scope() as session:
        return claim_next(session, worker=worker, resources=["cpu"], lease=lease)


def test_a_claimed_job_is_not_given_to_a_second_worker():
    assert claim("first", LONG) is not None
    assert claim("second", LONG) is None


def test_a_job_that_is_being_claimed_is_skipped_without_waiting():
    with session_scope() as session:
        assert claim_next(session, worker="first", resources=["cpu"], lease=LONG) is not None

        # The first claim is not committed yet, so its row lock is what protects the job.
        assert claim("second", LONG) is None


def test_a_worker_that_lost_its_lease_can_no_longer_save(tmp_path: Path):
    lost = claim("first", EXPIRED)
    taken_over = claim("second", LONG)
    assert lost and taken_over and lost.id == taken_over.id

    context = LeasedJobContext(lost, tmp_path)

    with pytest.raises(LeaseLost), context.db() as session:
        session.add(AppSetting(key="late-result", value=1))

    with pytest.raises(LeaseLost):
        context.progress(1, unit="files", stage="late")

    with pytest.raises(LeaseLost):
        context.checkpoint("late", {})

    with pytest.raises(LeaseLost):
        context.check_stop()

    with pytest.raises(LeaseLost), session_scope() as session:
        finish_succeeded(session, lost, None)

    with session_scope() as session:
        assert session.get(AppSetting, "late-result") is None

    with LeasedJobContext(taken_over, tmp_path).db() as session:
        session.add(AppSetting(key="result", value=1))

    with session_scope() as session:
        assert session.get(AppSetting, "result") is not None


def test_a_handler_can_use_savepoints_and_report_progress_in_one_transaction(tmp_path: Path):
    claimed = claim("first", LONG)
    assert claimed
    context = LeasedJobContext(claimed, tmp_path)

    with context.db() as session:
        with session.begin_nested():
            session.add(AppSetting(key="result", value=1))

        # Would wait for itself forever if the savepoint had locked the job.
        context.progress(1, 2, unit="files", stage="reading")

    with session_scope() as session:
        assert session.scalars(select(Job.progress_done)).one() == 1


def test_a_job_whose_workers_keep_disappearing_fails():
    assert claim("first", EXPIRED)
    assert claim("second", EXPIRED)

    with session_scope() as session:
        recover_lost_jobs(session)
        # The result may be saved: the next run looks.
        assert session.scalars(select(Job.state)).one() == "queued"

    assert claim("third", EXPIRED)
    assert claim("fourth", LONG) is None

    with session_scope() as session:
        job = session.scalars(select(Job)).one()
        attempts = session.scalars(select(JobAttempt).order_by(JobAttempt.number)).all()

        assert (job.state, job.error_code) == ("failed", "worker_lost")
        assert [(attempt.worker, attempt.outcome) for attempt in attempts] == [
            ("first", "lost"),
            ("second", "lost"),
            ("third", "failed"),
        ]


def test_a_handler_may_take_longer_than_its_lease(add_job_handler, tmp_path: Path):
    lease = timedelta(seconds=1.5)
    claims_meanwhile: list[ClaimedJob | None] = []

    def work(_context, _work) -> None:
        time.sleep(2.5)
        claims_meanwhile.append(claim("second", lease))

    add_job_handler(JobHandler(kind="test.slow", payload=Work, resource="cpu", run=work))

    with session_scope() as session:
        # The job of the fixture must not be what the second worker finds.
        service.request_cancel(session, session.scalars(select(Job.id)).one())
        job_id = service.enqueue(session, "test.slow", Work(), dedupe_key="slow", requested_by=OWNER).id

    claimed = claim("first", lease)
    assert claimed

    run_claimed_job(claimed, scratch_root=tmp_path, lease=lease)

    with session_scope() as session:
        job = session.get_one(Job, job_id)
        assert (claims_meanwhile, job.state, job.attempts) == ([None], "succeeded", 1)


@pytest.mark.parametrize(
    ("change_of_mind", "state"),
    [(service.resume, "queued"), (service.request_cancel, "cancelled")],
    ids=["resumed", "cancelled"],
)
def test_a_pause_that_was_withdrawn_does_not_stick(change_of_mind: Callable, state: str):
    claimed = claim("first", LONG)
    assert claimed

    with session_scope() as session:
        service.request_pause(session, claimed.id)

    # The owner acts between the handler's `check_stop` and the end of the attempt.
    with session_scope() as session:
        change_of_mind(session, claimed.id)

    with session_scope() as session:
        finish_stopped(session, claimed, "paused")

    with session_scope() as session:
        assert session.get_one(Job, claimed.id).state == state


def test_a_request_during_the_last_moments_of_a_job_is_not_lost():
    claimed = claim("first", LONG)
    assert claimed

    with session_scope() as session:
        service.enqueue(session, "test.work", Work(), dedupe_key="one", requested_by=OWNER)

    with session_scope() as session:
        finish_succeeded(session, claimed, None)

    successor = claim("second", LONG)

    assert successor is not None
    assert successor.id != claimed.id

    with session_scope() as session:
        assert session.get_one(Job, successor.id).target_id == "1"
        finish_succeeded(session, successor, None)

    # Once: nobody asked for it again while the second one ran.
    assert claim("third", LONG) is None


def test_a_rerun_belongs_to_whoever_asked_for_it():
    claimed = claim("first", LONG)
    assert claimed
    request_id = uuid4()

    with session_scope() as session:
        for actor, priority in ((APP, 10), (OWNER, 50)):
            service.enqueue(
                session,
                "test.work",
                Work(),
                dedupe_key="one",
                requested_by=actor,
                priority=priority,
                correlation_id=request_id,
            )

    with session_scope() as session:
        finish_succeeded(session, claimed, None)

    with session_scope() as session:
        rerun = session.scalars(select(Job).where(Job.state == "queued")).one()
        # The most urgent of the two requests, and the last one to ask.
        assert (rerun.requested_by, rerun.correlation_id, rerun.priority) == ("owner", request_id, 10)


def test_only_the_scratch_folders_of_running_attempts_are_kept(stores: Path):
    lost = claim("first", EXPIRED)
    running = claim("second", LONG)
    assert lost and running

    scratch = stores / "scratch"
    folders = {
        name: scratch / name
        for name in (f"{lost.id}_{lost.lease_token}", f"{running.id}_{running.lease_token}", "other-files")
    }

    for folder in folders.values():
        folder.mkdir()

    remove_abandoned_scratch(scratch)

    assert {folder.name for folder in scratch.iterdir()} == {
        f"{running.id}_{running.lease_token}",
        "other-files",
    }


def test_a_lost_job_of_a_resource_that_nobody_serves_is_taken_back():
    assert claim("first", EXPIRED)

    with session_scope() as session:
        assert recover_lost_jobs(session) == 1

    with session_scope() as session:
        job = session.scalars(select(Job)).one()
        assert (job.state, job.lease_token, job.error_code) == ("queued", None, "worker_lost")


def test_restarts_do_not_make_the_next_retry_wait_longer():
    for _ in range(80):
        interrupted = claim("first", LONG)
        assert interrupted

        with session_scope() as session:
            finish_stopped(session, interrupted, "interrupted")

    failing = claim("first", LONG)
    assert failing

    with session_scope() as session:
        finish_failed(session, failing, code="busy", detail="Busy.", retryable=True)

    with session_scope() as session:
        run_after = session.scalars(select(Job.run_after)).one()
        assert run_after is not None
        wait = run_after - session.scalars(select(func.now())).one()
        assert timedelta(0) < wait <= timedelta(seconds=10)


def test_progress_does_not_go_back_within_a_stage(tmp_path: Path):
    claimed = claim("first", LONG)
    assert claimed
    context = LeasedJobContext(claimed, tmp_path)

    def reported() -> float | None:
        with session_scope() as session:
            return session.scalars(select(Job.progress_done)).one()

    context.progress(5, 10, unit="files", stage="reading")
    context.progress(3, 10, unit="files", stage="reading")
    assert reported() == 5

    context.progress(1, 10, unit="files", stage="saving")
    assert reported() == 1


def test_a_handler_that_waits_for_its_own_lock_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(runner, "LONGEST_LOCK_WAIT", timedelta(milliseconds=100))
    claimed = claim("first", LONG)
    assert claimed
    context = LeasedJobContext(claimed, tmp_path)

    with pytest.raises(OperationalError), context.db() as session:
        # Asks for the job that is running now, which locks its row.
        service.enqueue(session, "test.work", Work(), dedupe_key="one", requested_by=OWNER)
        context.progress(1, unit="files", stage="reading")


def test_a_finished_job_is_saved_once_the_database_is_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(runner, "SAVE_AGAIN_SECONDS", 0)
    save = finish_succeeded
    failures = iter([True, True])

    def fail_twice(*arguments) -> None:
        if next(failures, False):
            raise OperationalError("COMMIT", {}, Exception("the database is restarting"))

        save(*arguments)

    monkeypatch.setattr("runback.jobs.leases.finish_succeeded", fail_twice)
    claimed = claim("first", LONG)
    assert claimed

    run_claimed_job(claimed, scratch_root=tmp_path, lease=LONG)

    with session_scope() as session:
        job = session.scalars(select(Job)).one()
        assert (job.state, job.attempts) == ("succeeded", 1)


@pytest.fixture
def two_exclusive_jobs(add_job_handler) -> None:
    """Two jobs about the same dataset, ahead of the job that every test here starts with."""
    add_job_handler(
        JobHandler(
            kind="test.exclusive",
            payload=Work,
            resource="scan",
            run=lambda _context, _work: None,
            exclusive=lambda _work: "dataset:1",
        )
    )

    with session_scope() as session:
        for key in ("this slot", "next slot"):
            service.enqueue(session, "test.exclusive", Work(), dedupe_key=key, requested_by=OWNER)


def claim_scan(worker: str) -> ClaimedJob | None:
    with session_scope() as session:
        return claim_next(session, worker=worker, resources=["scan"], lease=LONG)


def test_jobs_with_the_same_exclusive_key_run_after_each_other(two_exclusive_jobs):
    first = claim_scan("first")
    assert first
    assert claim_scan("second") is None

    with session_scope() as session:
        finish_succeeded(session, first, None)

    second = claim_scan("second")
    assert second and second.id != first.id


def test_two_workers_cannot_start_exclusive_jobs_at_the_same_moment(two_exclusive_jobs):
    claims: list[ClaimedJob | None] = []

    with session_scope() as session:
        first = claim_next(session, worker="first", resources=["scan"], lease=LONG)
        assert first

        # It cannot see the first claim yet, so only the unique index can stop it.
        second_worker = threading.Thread(target=lambda: claims.append(claim_scan("second")))
        second_worker.start()
        second_worker.join(timeout=0.5)
        assert second_worker.is_alive()

    second_worker.join()
    assert claims == [None]


def test_two_clicks_at_once_are_one_retry():
    with session_scope() as session:
        session.execute(update(Job).values(state="failed", error_code="busy"))
        job_id = session.scalars(select(Job.id)).one()

    results: list[str] = []

    def click() -> None:
        with session_scope() as session:
            results.append(service.retry(session, job_id).state)

    clicks = [threading.Thread(target=click) for _ in range(2)]

    for thread in clicks:
        thread.start()

    for thread in clicks:
        thread.join()

    assert results == ["queued", "queued"]

    with session_scope() as session:
        assert session.scalars(select(Job.state)).all() == ["queued"]


def test_a_retry_is_refused_when_the_same_work_is_being_queued_at_that_moment():
    with session_scope() as session:
        session.execute(update(Job).values(state="failed", error_code="busy"))
        job_id = session.scalars(select(Job.id)).one()

    refusals: list[str] = []

    def click() -> None:
        try:
            with session_scope() as session:
                service.retry(session, job_id)
        except Conflict as conflict:
            refusals.append(conflict.code)

    with session_scope() as session:
        service.enqueue(session, "test.work", Work(), dedupe_key="one", requested_by=APP)

        # The retry cannot see the new job yet, so only the unique index can stop it.
        retry = threading.Thread(target=click)
        retry.start()
        retry.join(timeout=0.5)
        assert retry.is_alive()

    retry.join()
    assert refusals == ["job_already_active"]

    with session_scope() as session:
        assert session.get_one(Job, job_id).state == "failed"
