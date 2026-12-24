"""A database that is away for a moment, and a handler that hangs."""

import threading
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import BaseModel
from sqlalchemy import Engine, select
from sqlalchemy.exc import OperationalError

from runback.activity.service import OWNER
from runback.core.db import session_scope
from runback.jobs import leases, runner, service
from runback.jobs.contracts import JobContext, JobHandler
from runback.jobs.leases import ClaimedJob, claim_next
from runback.jobs.models import Job
from runback.jobs.runner import run_claimed_job

LEASE = timedelta(seconds=30)


class Work(BaseModel):
    pass


def outage() -> OperationalError:
    return OperationalError("SELECT 1", {}, Exception("connection refused"))


def claim_work(add_job_handler, run, lease: timedelta = LEASE) -> ClaimedJob:
    add_job_handler(JobHandler(kind="test.work", payload=Work, resource="cpu", run=run))

    with session_scope() as session:
        service.enqueue(session, "test.work", Work(), dedupe_key="one", requested_by=OWNER)

    with session_scope() as session:
        claimed = claim_next(session, worker="test", resources=["cpu"], lease=lease)

    assert claimed is not None

    return claimed


def saved_job() -> Job:
    with session_scope() as session:
        job = session.scalars(select(Job)).one()
        session.expunge(job)

        return job


def test_a_short_outage_during_a_stop_check_does_not_end_the_work(
    committed_database: Engine, add_job_handler, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    lock_owned = leases.lock_owned
    failures = [outage(), outage()]

    def unreliable(db, claimed):
        if failures:
            raise failures.pop()

        return lock_owned(db, claimed)

    def work(context: JobContext, _work: Work) -> None:
        monkeypatch.setattr(leases, "lock_owned", unreliable)
        context.check_stop()
        context.progress(1, unit="files", stage="work")

    run_claimed_job(claim_work(add_job_handler, work), scratch_root=tmp_path, lease=LEASE)

    assert saved_job().state == "succeeded"


def test_work_that_the_database_broke_off_uses_up_no_try(
    committed_database: Engine, add_job_handler, tmp_path: Path
):
    def work(_context: JobContext, _work: Work) -> None:
        raise outage()

    run_claimed_job(claim_work(add_job_handler, work), scratch_root=tmp_path, lease=LEASE)

    job = saved_job()
    assert job.state == "queued"
    assert job.error_code is None
    assert job.max_attempts - job.attempts == 3


def test_a_handler_that_hangs_loses_its_job(
    committed_database: Engine, add_job_handler, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    monkeypatch.setattr(runner, "STALLED_AFTER", timedelta(seconds=0.2))
    given_up = threading.Event()

    def hang(_context: JobContext, _work: Work) -> None:
        assert given_up.wait(10)

    lease = timedelta(seconds=0.3)
    claimed = claim_work(add_job_handler, hang, lease)

    run_claimed_job(claimed, scratch_root=tmp_path, lease=lease, on_stalled=given_up.set)

    job = saved_job()
    assert (job.state, job.error_code, job.lease_token) == ("queued", "stalled", None)
