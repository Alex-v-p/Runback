from datetime import timedelta
from uuid import uuid4

import pytest
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.activity.service import OWNER, Actor
from runback.core import clock
from runback.core.errors import Conflict, NotFound
from runback.jobs import service
from runback.jobs.contracts import JobHandler
from runback.jobs.models import Job


class Work(BaseModel):
    size: int = 1


class OtherWork(BaseModel):
    pass


@pytest.fixture(autouse=True)
def handler(add_job_handler) -> None:
    add_job_handler(
        JobHandler(kind="test.work", payload=Work, resource="cpu", run=lambda _context, _work: None)
    )


def enqueue(db: Session, dedupe_key: str = "one", **options) -> Job:
    return service.enqueue(db, "test.work", Work(), dedupe_key=dedupe_key, requested_by=OWNER, **options)


def test_the_same_work_is_queued_once_while_it_is_active(db: Session):
    first = enqueue(db)

    assert enqueue(db).id == first.id
    assert enqueue(db, "two").id != first.id

    service.request_pause(db, first.id)
    assert enqueue(db).id == first.id

    service.request_cancel(db, first.id)
    assert enqueue(db).id != first.id
    assert db.scalar(select(func.count()).select_from(Job)) == 3


def test_an_exclusive_key_can_be_given_per_job(db: Session):
    assert enqueue(db, exclusive_key="scan:1").exclusive_key == "scan:1"
    assert enqueue(db, "two").exclusive_key is None


def test_a_job_takes_its_limits_from_the_handler(db: Session):
    job = service.enqueue(
        db, "test.work", Work(size=5), dedupe_key="x", requested_by=Actor("ai", "titles"), priority=10
    )

    assert (job.resource, job.max_attempts, job.priority, job.payload) == ("cpu", 3, 10, {"size": 5})
    assert job.requested_by == "ai:titles"


def test_unknown_kinds_and_wrong_payloads_are_programming_errors(db: Session):
    with pytest.raises(ValueError, match="No job handler"):
        service.enqueue(db, "test.unknown", Work(), dedupe_key="x", requested_by=OWNER)

    with pytest.raises(TypeError):
        service.enqueue(db, "test.work", OtherWork(), dedupe_key="x", requested_by=OWNER)


def test_a_paused_job_can_be_resumed(db: Session):
    job = enqueue(db)

    assert service.request_pause(db, job.id).state == "paused"
    assert service.resume(db, job.id).state == "queued"


def test_a_running_job_is_only_asked_to_stop(db: Session):
    job = enqueue(db)
    job.state = "running"
    db.flush()

    assert service.request_cancel(db, job.id).state == "running"
    assert job.cancel_requested_at is not None


def test_a_cancelled_job_can_be_retried_unless_the_work_is_active_again(db: Session):
    job = enqueue(db)
    service.request_cancel(db, job.id)

    replacement = enqueue(db)
    with pytest.raises(Conflict):
        service.retry(db, job.id)

    service.request_cancel(db, replacement.id)
    retried = service.retry(db, job.id)

    assert (retried.state, retried.finished_at) == ("queued", None)


def test_a_finished_job_cannot_be_paused_or_resumed(db: Session):
    job = enqueue(db)
    service.request_cancel(db, job.id)

    with pytest.raises(Conflict):
        service.request_pause(db, job.id)

    with pytest.raises(Conflict):
        service.resume(db, job.id)


def test_an_unknown_job_is_not_found(db: Session):
    with pytest.raises(NotFound):
        service.set_priority(db, uuid4(), 1)


def test_a_retry_does_not_wait_for_the_next_automatic_try(db: Session):
    job = enqueue(db, run_after=clock.now() + timedelta(hours=1))
    job.error_code = "source_offline"

    assert service.retry(db, job.id).run_after is None


def test_repeated_steering_is_recorded_once(db: Session):
    job = enqueue(db)

    for _ in range(2):
        service.request_pause(db, job.id)

    for _ in range(2):
        service.resume(db, job.id)

    for _ in range(2):
        service.set_priority(db, job.id, 5)

    for _ in range(2):
        service.request_cancel(db, job.id)

    for _ in range(2):
        service.retry(db, job.id)

    actions = db.scalars(select(ActivityEvent.action).order_by(ActivityEvent.id)).all()
    assert actions == ["job.pause", "job.resume", "job.priority", "job.cancel", "job.retry"]


def test_only_a_job_that_has_started_is_marked_to_run_again(db: Session):
    job = enqueue(db)
    assert enqueue(db).rerun_requested_at is None

    # Paused halfway: what it already read may be out of date.
    job.state = "paused"
    job.attempts = 1
    db.flush()

    assert enqueue(db).id == job.id
    assert job.rerun_requested_at is not None

    service.request_cancel(db, job.id)
    assert job.rerun_requested_at is None
