"""The work of each source: its counts, its failures and trying them again."""

from collections.abc import Callable

import pytest
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.activity.service import OWNER
from runback.core import clock
from runback.jobs import service
from runback.jobs.contracts import JobHandler
from runback.jobs.models import Job, JobState
from runback.sources.models import Source


class Work(BaseModel):
    path: str = ""


@pytest.fixture
def sources(db: Session) -> tuple[Source, Source]:
    first, second = (
        Source(key=key, display_name=key, root_path=key, origin="demo") for key in ("first", "second")
    )
    db.add_all([first, second])
    db.flush()

    return first, second


def end(job: Job, state: JobState) -> None:
    job.state = state
    job.finished_at = clock.now() if state in ("succeeded", "failed", "cancelled") else None


@pytest.fixture
def add_job(db: Session, add_job_handler) -> Callable[..., Job]:
    for kind in ("test.probe", "test.text"):
        add_job_handler(JobHandler(kind=kind, payload=Work, resource="cpu", run=lambda _context, _work: None))

    def add(
        source: Source, kind: str, key: str, state: JobState, error: str | None = None, *, path: str = ""
    ) -> Job:
        job = service.enqueue(
            db, kind, Work(path=path), dedupe_key=key, requested_by=OWNER, source_id=source.id
        )
        end(job, state)
        job.error_code = error
        job.error_detail = error and f"Reason: {error}"
        db.flush()

        return job

    return add


def test_work_is_counted_per_source_and_kind(db: Session, sources, add_job):
    first, second = sources
    add_job(first, "test.probe", "a", "queued")
    add_job(first, "test.probe", "b", "running")
    add_job(first, "test.probe", "c", "paused")
    add_job(first, "test.probe", "d", "failed", "damaged")
    add_job(first, "test.probe", "e", "failed", "damaged")
    add_job(first, "test.probe", "f", "failed", "offline")
    add_job(first, "test.probe", "g", "succeeded")
    add_job(second, "test.text", "h", "queued")

    work = service.work_by_source(db)

    [probing] = work[first.id]
    assert (probing.waiting, probing.running, probing.paused, probing.failed) == (1, 1, 1, 3)
    assert probing.failures == [
        service.FailureReason("damaged", "Reason: damaged", 2),
        service.FailureReason("offline", "Reason: offline", 1),
    ]
    assert [kind.kind for kind in work[second.id]] == ["test.text"]
    assert service.work_by_source(db, [second.id]).keys() == {second.id}


def test_a_failure_is_settled_by_a_later_run_of_the_same_work(db: Session, sources, add_job):
    source, _ = sources
    failed = add_job(source, "test.probe", "a", "failed", "offline")

    repeated = add_job(source, "test.probe", "a", "cancelled")
    assert service.find_jobs(db, limit=9, only_needing_attention=True) == [failed]

    end(repeated, "succeeded")
    db.flush()
    assert service.find_jobs(db, limit=9, only_needing_attention=True) == []
    assert service.work_by_source(db) == {}


@pytest.fixture
def scans_of_one_dataset(add_job_handler, add_job) -> None:
    """`test.scan` jobs share an exclusive key, whatever their payload. Needs `add_job` to add them."""
    add_job_handler(
        JobHandler(
            kind="test.scan",
            payload=Work,
            resource="scan",
            run=lambda _context, _work: None,
            exclusive=lambda _work: "dataset:1",
        )
    )


def test_other_work_with_the_same_exclusive_key_does_not_settle_a_failure(
    db: Session, sources, add_job, scans_of_one_dataset
):
    source, _ = sources
    failed = add_job(source, "test.scan", "a", "failed", "offline", path="a.mkv")
    add_job(source, "test.scan", "b", "succeeded", path="b.mkv")
    add_job(source, "test.scan", "c", "queued", path="c.mkv")

    assert service.work_by_source(db)[source.id][0].failed == 1
    assert service.retry_failed(db, source.id) == 1
    assert failed.state == "queued"


def test_trying_the_older_of_two_failed_runs_again_settles_both(
    db: Session, sources, add_job, scans_of_one_dataset
):
    source, _ = sources
    older = add_job(source, "test.scan", "10:00", "failed", "offline")
    add_job(source, "test.scan", "11:00", "failed", "offline")

    service.retry(db, older.id)
    assert service.find_jobs(db, limit=9, only_needing_attention=True) == []

    end(older, "succeeded")
    db.flush()
    assert service.find_jobs(db, limit=9, only_needing_attention=True) == []


def test_an_older_run_that_fails_again_after_a_newer_one_succeeded_counts(
    db: Session, sources, add_job, scans_of_one_dataset
):
    source, _ = sources
    older = add_job(source, "test.scan", "10:00", "failed", "offline")
    add_job(source, "test.scan", "11:00", "succeeded")
    assert service.find_jobs(db, limit=9, only_needing_attention=True) == []

    service.retry(db, older.id)
    end(older, "failed")
    db.flush()

    assert service.find_jobs(db, limit=9, only_needing_attention=True) == [older]


def test_a_paused_periodic_run_does_not_hide_a_later_failure(
    db: Session, sources, add_job, scans_of_one_dataset
):
    source, _ = sources
    add_job(source, "test.scan", "10:00", "paused")
    failed = add_job(source, "test.scan", "11:00", "failed", "offline")

    assert service.find_jobs(db, limit=9, only_needing_attention=True) == [failed]


def test_only_the_chosen_failed_work_runs_again(db: Session, sources, add_job):
    first, second = sources
    probe = add_job(first, "test.probe", "a", "failed", "offline")
    outdated = add_job(first, "test.text", "b", "failed", "offline")
    text = add_job(first, "test.text", "b", "failed", "offline")
    elsewhere = add_job(second, "test.probe", "c", "failed", "offline")

    assert service.retry_failed(db, first.id, kind="test.text") == 1
    assert [job.state for job in (probe, outdated, text, elsewhere)] == [
        "failed",
        "failed",
        "queued",
        "failed",
    ]

    assert service.retry_failed(db, first.id) == 1
    assert service.retry_failed(db, first.id) == 0
    assert (probe.state, elsewhere.state) == ("queued", "failed")

    events = db.scalars(select(ActivityEvent).order_by(ActivityEvent.id)).all()
    assert [(event.target_id, event.changes) for event in events] == [
        (str(first.id), {"kind": "test.text", "jobs": 1}),
        (str(first.id), {"kind": None, "jobs": 1}),
    ]
