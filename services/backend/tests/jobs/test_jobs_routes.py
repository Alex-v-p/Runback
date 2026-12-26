from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy.orm import Session

from runback.activity.service import OWNER
from runback.core.pagination import encode_cursor
from runback.jobs import service
from runback.jobs.contracts import JobHandler, PermanentJobError
from runback.jobs.models import Job
from runback.sources.models import Source


class Work(BaseModel):
    private: str = "handler input"


def fail(_context, _work) -> None:
    raise PermanentJobError("damaged", "The file is damaged.")


@pytest.fixture(autouse=True)
def handler(add_job_handler) -> None:
    add_job_handler(JobHandler(kind="test.work", payload=Work, resource="cpu", run=fail))


def add_job(db: Session, key: str = "one", **options) -> Job:
    job = service.enqueue(db, "test.work", Work(), dedupe_key=key, requested_by=OWNER, **options)
    db.commit()

    return job


def test_the_list_is_empty_without_jobs(signed_in_client: TestClient):
    assert signed_in_client.get("/api/jobs").json()["items"] == []


def test_the_list_is_paged_and_filtered(signed_in_client: TestClient, db: Session):
    jobs = [add_job(db, key, target_type="entry", target_id=key) for key in ("a", "b", "c")]
    service.request_pause(db, jobs[0].id)
    db.commit()

    first = signed_in_client.get("/api/jobs", params={"limit": 2}).json()
    second = signed_in_client.get("/api/jobs", params={"limit": 2, "cursor": first["next_cursor"]}).json()

    assert [job["id"] for job in first["items"] + second["items"]] == [str(job.id) for job in reversed(jobs)]
    assert second["next_cursor"] is None

    paused = signed_in_client.get("/api/jobs", params={"state": ["paused", "failed"]}).json()["items"]
    about_b = signed_in_client.get("/api/jobs", params={"target_type": "entry", "target_id": "b"}).json()

    assert [job["target_id"] for job in paused] == ["a"]
    assert [job["target_id"] for job in about_b["items"]] == ["b"]


def test_a_cursor_of_another_list_is_refused(signed_in_client: TestClient):
    cursor = encode_cursor(["games:title", str(uuid4())])
    answer = signed_in_client.get("/api/jobs", params={"cursor": cursor})

    assert (answer.status_code, answer.json()["code"]) == (400, "invalid_cursor")


def test_a_cursor_that_is_not_a_job_is_refused(signed_in_client: TestClient):
    # base64 of ["x"]
    answer = signed_in_client.get("/api/jobs", params={"cursor": "WyJ4Il0"})

    assert (answer.status_code, answer.json()["code"]) == (400, "invalid_cursor")


def test_a_failed_job_shows_its_attempts_and_can_be_tried_again(
    signed_in_client: TestClient, db: Session, run_jobs
):
    job = add_job(db)
    run_jobs()

    response = signed_in_client.get(f"/api/jobs/{job.id}")
    shown = response.json()

    assert (shown["job"]["state"], shown["job"]["error_detail"]) == ("failed", "The file is damaged.")
    assert [attempt["outcome"] for attempt in shown["attempts"]] == ["failed"]
    assert "handler input" not in response.text

    assert signed_in_client.post(f"/api/jobs/{job.id}/retry").json()["state"] == "queued"


def test_a_job_can_be_steered(signed_in_client: TestClient, db: Session):
    address = f"/api/jobs/{add_job(db).id}"

    assert signed_in_client.post(f"{address}/pause").json()["state"] == "paused"
    assert signed_in_client.post(f"{address}/resume").json()["state"] == "queued"
    assert signed_in_client.put(f"{address}/priority", json={"priority": 5}).json()["priority"] == 5
    assert signed_in_client.post(f"{address}/cancel").json()["state"] == "cancelled"

    assert signed_in_client.post(f"{address}/pause").json()["code"] == "job_wrong_state"
    assert signed_in_client.put(f"{address}/priority", json={"priority": -1}).status_code == 422


def test_failed_work_of_a_source_can_be_tried_again(signed_in_client: TestClient, db: Session, run_jobs):
    source = Source(key="demo", display_name="Demo", root_path="demo", origin="demo")
    db.add(source)
    db.flush()
    add_job(db, source_id=source.id)
    run_jobs()

    attention = signed_in_client.get("/api/jobs", params={"needs_attention": True}).json()["items"]
    assert len(attention) == 1

    answer = signed_in_client.post("/api/jobs/retry-failed", json={"source_id": str(source.id)})
    assert answer.json() == {"jobs": 1}


def test_an_unknown_job_is_not_found(signed_in_client: TestClient):
    assert signed_in_client.get(f"/api/jobs/{uuid4()}").json()["code"] == "job_not_found"
