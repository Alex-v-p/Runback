"""The history entry about how work ended."""

from datetime import timedelta
from uuid import uuid4

import pytest
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.activity.service import APP, OWNER, Actor, record
from runback.core import clock
from runback.core.browser import Browser, acting_in
from runback.core.models import AppSetting
from runback.jobs import service
from runback.jobs.contracts import JobHandler, PermanentJobError, RetryableJobError
from runback.jobs.leases import claim_next, finish_cancelled, recover_lost_jobs
from runback.jobs.models import Job
from runback.jobs.results import OWN_STOP_ENTRIES, WORK_ACTIONS


class Work(BaseModel):
    number: int = 1


@pytest.fixture
def outcome(add_job_handler) -> dict:
    """What the handler does: raises `outcome["error"]`, or succeeds without one."""
    outcome: dict = {"error": None}

    def run(_context, _work) -> None:
        if outcome["error"] is not None:
            raise outcome["error"]

    add_job_handler(JobHandler(kind="test.work", payload=Work, resource="cpu", run=run, max_attempts=2))

    return outcome


def add_job(db: Session, *, requested_by: Actor = OWNER, key: str = "one", asked: bool = False) -> Job:
    job = service.enqueue(
        db,
        "test.work",
        Work(),
        dedupe_key=key,
        requested_by=requested_by,
        target_type="content",
        target_id=str(uuid4()) if asked else "one",
    )

    if asked:
        event = record(
            db,
            actor=OWNER,
            action="test.requested",
            target_type="content",
            target_id=job.target_id,
            outcome="pending",
            summary="Asked",
            source="test",
        )
        job.asked_event_id = event.id

    db.commit()

    return job


def entries(db: Session) -> list[ActivityEvent]:
    return list(
        db.scalars(
            select(ActivityEvent)
            .where(ActivityEvent.action.in_(WORK_ACTIONS))
            .order_by(ActivityEvent.occurred_at, ActivityEvent.id)
        )
    )


def facts(entry: ActivityEvent) -> dict:
    assert entry.facts is not None

    return entry.facts


def test_asked_work_that_succeeds_answers_the_request(db: Session, outcome, run_jobs):
    job = add_job(db, asked=True)

    run_jobs()

    [entry] = entries(db)
    assert (entry.action, entry.outcome) == ("work.finished", "succeeded")
    assert entry.answers_event_id == job.asked_event_id
    assert facts(entry)["work"] == "test.work"


def test_a_failure_is_written_once_after_the_last_try(db: Session, outcome, run_jobs):
    outcome["error"] = RetryableJobError("busy", "Busy.", retry_after=timedelta(microseconds=1))
    job = add_job(db, asked=True)

    run_jobs()

    [entry] = entries(db)
    assert (entry.action, entry.outcome, entry.actor_type) == ("work.failed", "failed", "app")
    assert facts(entry)["error_code"] == "busy"
    assert entry.answers_event_id == job.asked_event_id


def test_work_whose_worker_died_on_its_last_try_is_written_as_failed(db: Session, outcome):
    add_job(db, asked=True)

    # Two tries, and one more look whether the work was done.
    for _ in range(3):
        assert entries(db) == []
        claim_next(db, worker="killed", resources=["cpu"], lease=timedelta(seconds=-1))
        recover_lost_jobs(db)

    [entry] = entries(db)
    assert (entry.action, facts(entry)["error_code"]) == ("work.failed", "worker_lost")


def test_cancelling_work_that_waits_is_written_once(db: Session, outcome):
    job = add_job(db, asked=True)

    service.request_cancel(db, job.id)
    service.request_cancel(db, job.id)

    [entry] = entries(db)
    assert (entry.action, entry.outcome, entry.actor_type) == ("work.cancelled", "cancelled", "owner")


def test_trying_asked_work_again_makes_it_busy_and_then_done(db: Session, outcome, run_jobs):
    outcome["error"] = PermanentJobError("damaged", "Damaged.")
    job = add_job(db, asked=True)
    run_jobs()

    outcome["error"] = None
    service.retry(db, job.id)
    db.commit()
    run_jobs()

    assert [entry.action for entry in entries(db)] == ["work.failed", "work.retried", "work.finished"]
    assert {entry.answers_event_id for entry in entries(db)} == {job.asked_event_id}


def test_a_failed_job_that_runs_again_for_a_newer_request_is_not_written(db: Session, outcome):
    job = add_job(db, asked=True)
    claim_next(db, worker="first", resources=["cpu"], lease=timedelta(seconds=-1))
    db.execute(update(Job).where(Job.id == job.id).values(max_attempts=1, rerun_requested_at=clock.now()))

    recover_lost_jobs(db)

    assert entries(db) == []


def test_regular_work_that_keeps_failing_has_one_entry_until_it_works(db: Session, outcome, run_jobs):
    outcome["error"] = PermanentJobError("broken", "Broken.")

    for key in ("first", "second"):
        add_job(db, requested_by=APP, key=key)
        run_jobs()

    outcome["error"] = None
    add_job(db, requested_by=APP, key="third")
    run_jobs()
    add_job(db, requested_by=APP, key="fourth")
    run_jobs()

    failed, finished = entries(db)
    assert (failed.action, finished.action) == ("work.failed", "work.finished")
    assert finished.answers_event_id == failed.id


def test_the_entry_about_a_preview_names_its_asset(db: Session, add_job_handler):
    class Preview(BaseModel):
        asset_id: str

    add_job_handler(JobHandler(kind="test.preview", payload=Preview, resource="cpu", run=lambda _c, _w: None))
    job = service.enqueue(db, "test.preview", Preview(asset_id="a1"), dedupe_key="a1", requested_by=OWNER)

    service.request_cancel(db, job.id)

    [entry] = entries(db)
    assert facts(entry)["asset_id"] == "a1"


def test_a_result_that_was_saved_before_the_worker_died_is_not_called_failed(db: Session, outcome, run_jobs):
    job = add_job(db, asked=True)
    db.execute(update(Job).where(Job.id == job.id).values(max_attempts=1))
    claim_next(db, worker="killed", resources=["cpu"], lease=timedelta(seconds=-1))
    recover_lost_jobs(db)
    db.commit()

    # The handler sees that the result is there.
    run_jobs()

    assert [entry.action for entry in entries(db)] == ["work.finished"]


def test_a_failure_after_the_result_was_saved_is_looked_at_once_more(db: Session, add_job_handler, run_jobs):
    def work(context, _work) -> None:
        with context.db() as session:
            if session.get(AppSetting, "result") is not None:
                return

            session.add(AppSetting(key="result", value=1))

        raise RuntimeError("Could not remove the older file")

    add_job_handler(JobHandler(kind="test.saves", payload=Work, resource="cpu", run=work, max_attempts=1))
    job = service.enqueue(db, "test.saves", Work(), dedupe_key="one", requested_by=OWNER)
    db.commit()
    run_jobs()
    db.execute(update(Job).values(run_after=None))
    db.commit()
    run_jobs()

    db.refresh(job)
    assert job.state == "succeeded"
    assert entries(db) == []


def test_work_of_the_app_that_the_owner_tries_again_is_theirs(db: Session, outcome, run_jobs):
    outcome["error"] = PermanentJobError("damaged", "Damaged.")
    job = add_job(db, requested_by=APP)
    run_jobs()

    service.retry(db, job.id)
    db.commit()
    run_jobs()

    assert [entry.action for entry in entries(db)] == ["work.failed", "work.failed"]
    assert service.find_jobs(db, limit=9, only_asked_by_owner=True) == [job]


def test_the_entry_names_the_browser_that_stopped_waiting_work(db: Session, outcome):
    with acting_in(Browser("Phone", None)):
        job = add_job(db, asked=True)

    with acting_in(Browser("TV", None)):
        service.request_cancel(db, job.id)

    [entry] = entries(db)
    assert entry.device_label == "TV"


def test_a_second_stop_of_the_same_scan_is_written(db: Session, outcome, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setitem(OWN_STOP_ENTRIES, "test.work", "test.stopped")
    job = add_job(db)

    def stop(*, handler_writes: bool) -> None:
        claimed = claim_next(db, worker="test", resources=["cpu"], lease=timedelta(minutes=1))
        assert claimed

        if handler_writes:
            record(
                db,
                actor=OWNER,
                action="test.stopped",
                target_type="library",
                target_id=None,
                outcome="cancelled",
                summary="Stopped",
                source="test",
                correlation_id=job.correlation_id,
            )

        finish_cancelled(db, claimed)
        db.commit()

    stop(handler_writes=True)
    assert entries(db) == []

    service.retry(db, job.id)
    db.commit()
    stop(handler_writes=False)
    assert [entry.action for entry in entries(db)] == ["work.cancelled"]
