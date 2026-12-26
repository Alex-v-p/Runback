"""Work that waits: for a source, for its turn, and what moves it up or removes it."""

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from runback.activity.service import APP, OWNER, Actor
from runback.core import clock
from runback.jobs import cleanup, service
from runback.jobs.cleanup import remove_old_jobs
from runback.jobs.contracts import JobHandler, RetryableJobError
from runback.jobs.hanging import wake_work_of_healthy_sources
from runback.jobs.jobs import CleanUpPayload
from runback.jobs.models import Job, JobAttempt, JobCheckpoint, JobState
from runback.jobs.playing import something_plays
from runback.library.models import PlaybackPosition
from runback.media.service import ContentPayload
from runback.sources.models import Content, Source


class Work(BaseModel):
    number: int = 1


def away(_context, _work) -> None:
    raise RetryableJobError("source_offline", "The source is offline.")


@pytest.fixture(autouse=True)
def handlers(add_job_handler) -> None:
    add_job_handler(JobHandler(kind="test.away", payload=Work, resource="cpu", run=away))
    add_job_handler(JobHandler(kind="test.once", payload=Work, resource="cpu", run=away, max_attempts=1))


def add_job(db: Session, kind: str = "test.away", key: str = "one", actor: Actor = APP, **options) -> Job:
    job = service.enqueue(db, kind, Work(), dedupe_key=key, requested_by=actor, **options)
    db.commit()

    return job


def test_a_source_that_is_away_uses_up_no_try(db: Session, run_jobs):
    job = add_job(db)

    for _ in range(5):
        run_jobs()
        db.refresh(job)

        assert (job.state, job.waiting_reason) == ("queued", "source_offline")
        assert job.max_attempts - job.attempts == 3

        job.run_after = None
        db.commit()


def test_work_with_a_single_try_fails_at_once_when_its_source_is_away(db: Session, run_jobs):
    job = add_job(db, "test.once")

    run_jobs()

    db.refresh(job)
    assert job.state == "failed"


def test_work_that_waits_for_a_source_starts_when_it_is_woken(db: Session, run_jobs):
    source = Source(key="nas", display_name="NAS", root_path="nas", origin="configured")
    db.add(source)
    db.flush()
    job = add_job(db, source_id=source.id)
    run_jobs()

    assert service.wake_waiting(db, source.id) == 1

    db.refresh(job)
    assert job.run_after is None
    assert job.waiting_reason is None


def test_asking_again_moves_waiting_work_up_without_a_second_run(db: Session, run_jobs):
    job = add_job(db)
    run_jobs()

    add_job(db, actor=APP, priority=200)
    db.refresh(job)
    assert job.run_after is not None

    add_job(db, actor=OWNER, priority=10)

    db.refresh(job)
    assert job.priority == 10
    assert job.run_after is None
    assert job.waiting_reason is None
    assert job.requested_by == "owner"
    assert job.rerun_requested_at is None


def test_the_list_tells_how_many_jobs_come_first(signed_in_client: TestClient, db: Session):
    first = add_job(db, key="first", priority=1)
    second = add_job(db, key="second")

    jobs = signed_in_client.get("/api/jobs").json()["items"]

    assert {job["id"]: job["ahead"] for job in jobs} == {str(first.id): 0, str(second.id): 1}


def test_the_files_on_screen_go_first(signed_in_client: TestClient, db: Session):
    def pictures_of(content_id: UUID) -> Job:
        return service.enqueue(
            db,
            "media.pictures",
            ContentPayload(content_id=content_id),
            dedupe_key=str(content_id),
            requested_by=APP,
            target_type="content",
            target_id=str(content_id),
        )

    seen = uuid4()
    shown = pictures_of(seen)
    other = pictures_of(uuid4())
    db.commit()

    answer = signed_in_client.post("/api/jobs/go-first", json={"target_ids": [str(seen)]})

    assert answer.json() == {"jobs": 1}
    db.refresh(shown)
    db.refresh(other)
    assert shown.priority < other.priority


def test_moving_files_up_needs_a_session_and_a_limited_list(client: TestClient, signed_in_client: TestClient):
    too_many = {"target_ids": [str(uuid4()) for _ in range(401)]}

    assert signed_in_client.post("/api/jobs/go-first", json=too_many).status_code == 422
    signed_in_client.cookies.clear()
    assert signed_in_client.post("/api/jobs/go-first", json={"target_ids": [str(uuid4())]}).status_code == 401


def test_only_the_owners_work_that_ended_lately_can_be_asked_for(signed_in_client: TestClient, db: Session):
    owners = add_job(db, key="owners", actor=OWNER)
    apps = add_job(db, key="apps")
    service.request_cancel(db, owners.id)
    service.request_cancel(db, apps.id)
    db.commit()
    a_minute_ago = (clock.now() - timedelta(minutes=1)).isoformat()

    answer = signed_in_client.get("/api/jobs", params={"asked_by_owner": True, "ended_after": a_minute_ago})

    assert [job["id"] for job in answer.json()["items"]] == [str(owners.id)]


def test_old_jobs_go_only_when_the_same_work_succeeded_since(db: Session):
    long_ago = clock.now() - timedelta(days=30)

    def ended(key: str, state: JobState, minutes: int) -> Job:
        job = add_job(db, key=key)
        job.state = state
        job.finished_at = long_ago + timedelta(minutes=minutes)
        db.add(JobAttempt(job_id=job.id, number=1, worker="test"))
        db.add(JobCheckpoint(job_id=job.id, key="steps", data={}))
        db.commit()

        return job

    ended("a", "succeeded", 1)
    ended("b", "failed", 2)
    latest = ended("c", "succeeded", 3)
    can_be_retried = ended("d", "failed", 4)

    assert remove_old_jobs(db) == 2

    assert set(db.scalars(select(Job.id))) == {latest.id, can_be_retried.id}
    # What a next try needs stays.
    assert list(db.scalars(select(JobCheckpoint.job_id))) == [can_be_retried.id]


def test_something_plays_for_half_a_minute_after_a_saved_place(db: Session):
    content = Content(media_kind="video", size_bytes=1, fingerprint="a", fingerprint_kind="full")
    db.add(content)
    db.flush()
    db.add(PlaybackPosition(content_id=content.id, position_ms=1000))
    db.flush()

    assert something_plays(db)

    db.execute(update(PlaybackPosition).values(updated_at=clock.now() - timedelta(seconds=31)))

    assert not something_plays(db)


def test_work_whose_source_was_removed_ends(db: Session, add_job_handler, run_jobs):
    def no_source(_context, _work) -> None:
        raise RetryableJobError("source_unknown", "Its source may be offline.", timedelta(seconds=-1))

    add_job_handler(JobHandler(kind="test.gone", payload=Work, resource="cpu", run=no_source))
    job = add_job(db, "test.gone")

    run_jobs()

    db.refresh(job)
    assert (job.state, job.error_code) == ("failed", "source_unknown")
    assert job.error_detail is not None
    assert "offline" not in job.error_detail


def test_a_long_absence_keeps_one_attempt_and_looks_less_often(db: Session, run_jobs):
    job = add_job(db)
    pauses: list[float] = []

    for _ in range(12):
        run_jobs()
        db.refresh(job)
        assert job.run_after is not None
        pause = job.run_after - db.scalars(select(func.clock_timestamp())).one()
        pauses.append(round(pause.total_seconds() / 60))
        # The pause passes.
        db.execute(update(JobAttempt).values(started_at=JobAttempt.started_at - pause))
        db.execute(update(Job).values(run_after=None))
        db.commit()

    assert pauses[:4] == [10, 10, 20, 40]
    assert set(pauses[4:]) == {60}
    assert len(service.attempts_of(db, job.id)) == 1


def test_a_missed_wake_up_is_made_up_for(db: Session, run_jobs):
    source = Source(key="nas", display_name="NAS", root_path="nas", origin="configured", health="offline")
    db.add(source)
    db.flush()
    job = add_job(db, source_id=source.id)
    run_jobs()
    assert wake_work_of_healthy_sources(db) == 0

    source.health = "healthy"
    source.health_checked_at = clock.now() + timedelta(seconds=1)
    db.flush()

    assert wake_work_of_healthy_sources(db) == 1
    db.refresh(job)
    assert (job.run_after, job.waiting_reason) == (None, None)


def test_old_jobs_go_in_steps(db: Session, run_jobs, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(cleanup, "JOBS_PER_STEP", 2)
    long_ago = clock.now() - timedelta(days=30)

    for number in range(6):
        job = add_job(db, key=str(number))
        job.state = "succeeded"
        job.finished_at = long_ago + timedelta(minutes=number)

    service.enqueue(db, "jobs.clean_up", CleanUpPayload(), dedupe_key="now", requested_by=APP)
    db.commit()
    run_jobs()

    assert db.scalar(select(func.count()).where(Job.kind == "test.away")) == 1
    assert db.scalars(select(Job.result).where(Job.kind == "jobs.clean_up")).one() == {"removed": 5}


def test_counting_the_jobs_ahead_stops_somewhere(db: Session, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(service, "MOST_AHEAD", 2)
    jobs = [add_job(db, key=str(number)) for number in range(5)]

    assert service.jobs_ahead(db, jobs)[jobs[-1].id] == 2
