"""Two workers and one job. Needs real commits, because the workers use their own connections."""

import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import BaseModel
from sqlalchemy import Engine, select

from runback.activity.service import OWNER
from runback.core.db import session_scope
from runback.core.models import AppSetting
from runback.jobs import service
from runback.jobs.contracts import JobHandler, LeaseLost
from runback.jobs.leases import ClaimedJob, claim_next, finish_stopped, finish_succeeded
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
    assert claim("third", LONG) is None

    with session_scope() as session:
        job = session.scalars(select(Job)).one()
        attempts = session.scalars(select(JobAttempt).order_by(JobAttempt.number)).all()

        assert (job.state, job.error_code) == ("failed", "worker_lost")
        assert [(attempt.worker, attempt.outcome) for attempt in attempts] == [
            ("first", "lost"),
            ("second", "lost"),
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
