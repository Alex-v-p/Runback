"""Two workers and one job. Needs real commits, because the workers use their own connections."""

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
from runback.jobs.leases import ClaimedJob, claim_next, finish_succeeded
from runback.jobs.models import Job, JobAttempt
from runback.jobs.runner import LeasedJobContext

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
        service.enqueue(session, "test.work", Work(), dedupe_key="one", requested_by=OWNER)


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
