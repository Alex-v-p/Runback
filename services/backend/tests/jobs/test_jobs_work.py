"""The work of each source: its counts, its failures and trying them again."""

from collections.abc import Callable

import pytest
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.activity.service import OWNER
from runback.jobs import service
from runback.jobs.contracts import JobHandler
from runback.jobs.models import Job, JobState
from runback.sources.models import Source


class Work(BaseModel):
    pass


@pytest.fixture
def sources(db: Session) -> tuple[Source, Source]:
    first, second = (
        Source(key=key, display_name=key, root_path=key, origin="demo") for key in ("first", "second")
    )
    db.add_all([first, second])
    db.flush()

    return first, second


@pytest.fixture
def add_job(db: Session, add_job_handler) -> Callable[..., Job]:
    for kind in ("test.probe", "test.text"):
        add_job_handler(JobHandler(kind=kind, payload=Work, resource="cpu", run=lambda _context, _work: None))

    def add(source: Source, kind: str, key: str, state: JobState, error: str | None = None) -> Job:
        job = service.enqueue(db, kind, Work(), dedupe_key=key, requested_by=OWNER, source_id=source.id)
        job.state = state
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

    repeated.state = "succeeded"
    db.flush()
    assert service.find_jobs(db, limit=9, only_needing_attention=True) == []
    assert service.work_by_source(db) == {}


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
