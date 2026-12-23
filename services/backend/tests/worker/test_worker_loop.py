from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity.service import OWNER
from runback.core.correlation import current_correlation_id
from runback.jobs import service
from runback.jobs.contracts import (
    JobContext,
    JobHandler,
    PermanentJobError,
    RetryableJobError,
)
from runback.jobs.models import Job, JobAttempt
from runback.worker.loop import WorkerLoop


class Work(BaseModel):
    pass


@pytest.fixture
def run_work(db: Session, add_job_handler, run_jobs) -> Callable[..., Job]:
    """Queues one job for the given function, runs what is due and returns the job."""

    def run(work: Callable[[JobContext, Work], dict | None], **options) -> Job:
        add_job_handler(JobHandler(kind="test.work", payload=Work, resource="cpu", run=work))
        job = service.enqueue(db, "test.work", Work(), dedupe_key="one", requested_by=OWNER, **options)
        db.commit()

        run_jobs()
        db.refresh(job)

        return job

    return run


def outcomes(db: Session) -> list[str | None]:
    return list(db.scalars(select(JobAttempt.outcome).order_by(JobAttempt.number)))


def test_a_job_runs_with_its_correlation_and_private_scratch_space(run_work, stores: Path):
    request_id = uuid4()
    seen: dict[str, object] = {}

    def work(context: JobContext, _work: Work) -> dict:
        seen["correlation"] = current_correlation_id()
        seen["folder"] = context.scratch_dir
        (context.scratch_dir / "partial.mp4").touch()
        context.progress(3, 4, unit="files", stage="copying")

        return {"files": 3}

    job = run_work(work, correlation_id=request_id)

    assert (job.state, job.result, job.progress_done, job.stage) == ("succeeded", {"files": 3}, 3, "copying")
    assert job.lease_token is None
    assert seen["correlation"] == request_id
    assert Path(str(seen["folder"])).parent == stores / "scratch"
    assert list((stores / "scratch").iterdir()) == []


def test_a_retryable_error_queues_the_job_for_later(run_work, db: Session):
    def work(_context: JobContext, _work: Work) -> None:
        raise RetryableJobError("source_offline", "The archive is offline.", timedelta(minutes=5))

    job = run_work(work)

    assert (job.state, job.attempts, job.error_code) == ("queued", 1, "source_offline")
    assert job.run_after is not None
    assert outcomes(db) == ["retrying"]


def test_retries_are_bounded_and_can_be_granted_again(run_work, run_jobs, db: Session):
    def work(_context: JobContext, _work: Work) -> None:
        raise RetryableJobError("busy", "Busy.", timedelta(seconds=-1))

    job = run_work(work)
    assert (job.state, job.attempts) == ("failed", 3)

    service.retry(db, job.id)
    db.commit()
    run_jobs()
    db.refresh(job)

    assert (job.state, job.attempts) == ("failed", 6)


def test_a_permanent_error_is_not_retried(run_work, db: Session):
    def work(_context: JobContext, _work: Work) -> None:
        raise PermanentJobError("damaged", "The file is damaged.")

    job = run_work(work)

    assert (job.state, job.error_detail) == ("failed", "The file is damaged.")
    assert outcomes(db) == ["failed"]


def test_an_error_about_a_name_that_is_not_utf8_keeps_its_reason(run_work, db: Session):
    name = b"Run \xe9.mp4".decode("utf-8", "surrogateescape")

    def work(_context: JobContext, _work: Work) -> None:
        raise PermanentJobError("damaged", f"{name}\0 is damaged.")

    job = run_work(work)

    assert (job.state, job.error_code, job.error_detail) == ("failed", "damaged", "Run ?.mp4 is damaged.")
    assert outcomes(db) == ["failed"]


def test_a_result_is_made_storable(run_work):
    name = b"Run \xe9.mp4".decode("utf-8", "surrogateescape")

    def work(_context: JobContext, _work: Work) -> dict:
        return {"id": UUID(int=1), "names": [name, "tag\0"]}

    job = run_work(work)

    assert (job.state, job.result) == ("succeeded", {"id": str(UUID(int=1)), "names": ["Run ?.mp4", "tag"]})


@pytest.mark.parametrize("value", [object(), float("nan")], ids=["not JSON", "refused by PostgreSQL"])
def test_a_result_that_cannot_be_stored_fails_once_with_that_reason(run_work, db: Session, value: object):
    job = run_work(lambda _context, _work: {"value": value})

    assert (job.state, job.error_code, job.result) == ("failed", "result_not_saved", None)
    assert outcomes(db) == ["failed"]


def test_without_scratch_space_a_job_is_tried_again_later(run_work, db: Session, stores: Path):
    (stores / "scratch").rmdir()
    # A file in its place: a folder without write permission would not stop a test that runs as root.
    (stores / "scratch").touch()

    job = run_work(lambda _context, _work: None)

    assert (job.state, job.error_code) == ("queued", "scratch_unavailable")
    assert job.run_after is not None
    assert outcomes(db) == ["retrying"]


def test_an_unexpected_error_does_not_show_its_text(run_work):
    def work(_context: JobContext, _work: Work) -> None:
        raise RuntimeError("/private/path")

    job = run_work(work)

    assert (job.state, job.error_code) == ("queued", "unexpected_error")
    assert "/private/path" not in job.error_detail


def test_a_cancelled_job_stops_at_the_next_check(run_work, db: Session):
    def work(context: JobContext, _work: Work) -> None:
        with context.db() as session:
            service.request_cancel(session, context.job_id)

        context.check_stop()
        raise AssertionError("not reached")

    assert run_work(work).state == "cancelled"
    assert outcomes(db) == ["cancelled"]


def test_a_paused_job_continues_from_its_checkpoint(run_work, run_jobs, db: Session):
    def work(context: JobContext, _work: Work) -> dict:
        done = context.load_checkpoint("part-1")

        if done is not None:
            return done

        context.checkpoint("part-1", {"frames": 0})
        context.checkpoint("part-1", {"frames": 12})

        with context.db() as session:
            service.request_pause(session, context.job_id)

        context.check_stop()
        raise AssertionError("not reached")

    job = run_work(work)
    assert (job.state, outcomes(db)) == ("paused", ["paused"])

    service.resume(db, job.id)
    db.commit()
    run_jobs()
    db.refresh(job)

    assert (job.state, job.result) == ("succeeded", {"frames": 12})


def test_a_library_that_exits_only_fails_its_job(run_work):
    def work(_context: JobContext, _work: Work) -> None:
        raise SystemExit(1)

    assert run_work(work).error_code == "unexpected_error"


def test_urgent_jobs_run_first(db: Session, add_job_handler, run_jobs):
    order: list[str] = []

    class Named(BaseModel):
        name: str

    add_job_handler(
        JobHandler(
            kind="test.named",
            payload=Named,
            resource="media",
            run=lambda _context, work: order.append(work.name),
        )
    )

    for name, priority in (("later", 200), ("first", 10), ("normal", 100)):
        service.enqueue(
            db, "test.named", Named(name=name), dedupe_key=name, requested_by=OWNER, priority=priority
        )

    db.commit()

    assert run_jobs() == 3
    assert order == ["first", "normal", "later"]


def test_a_worker_that_shuts_down_puts_its_job_back(db: Session, add_job_handler, stores: Path):
    loop = WorkerLoop(name="test-worker", resources=["cpu"], scratch_root=stores / "scratch")

    def work(context: JobContext, _work: Work) -> None:
        loop.stop()
        context.check_stop()
        raise AssertionError("not reached")

    add_job_handler(JobHandler(kind="test.work", payload=Work, resource="cpu", run=work))
    job = service.enqueue(db, "test.work", Work(), dedupe_key="one", requested_by=OWNER)
    db.commit()

    loop.run_once()
    db.refresh(job)

    assert (job.state, job.max_attempts - job.attempts) == ("queued", 3)
    assert outcomes(db) == ["interrupted"]
