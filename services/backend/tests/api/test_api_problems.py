"""The error format, the log line and the transaction around a request."""

import logging

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from runback.api.app import create_app
from runback.core.correlation import current_correlation_id
from runback.core.db import DbSession
from runback.core.errors import NotFound
from runback.core.models import AppSetting


class Credentials(BaseModel):
    password: int


@pytest.fixture
def failing_client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    router = APIRouter()

    @router.get("/correlation")
    def correlation() -> str:
        return str(current_correlation_id())

    @router.get("/missing")
    def missing(db: DbSession) -> None:
        db.add(AppSetting(key="half-done", value=1))
        db.flush()
        raise NotFound("This recording does not exist.", code="recording_not_found")

    @router.get("/crash")
    def crash() -> None:
        raise RuntimeError("internal text")

    @router.post("/credentials")
    def credentials(_body: Credentials) -> None: ...

    @router.get("/failing-commit")
    def failing_commit(db: DbSession) -> str:
        # Deferred, so the violation only shows at the commit.
        db.execute(text("CREATE TEMP TABLE late (id int UNIQUE DEFERRABLE INITIALLY DEFERRED)"))
        db.execute(text("INSERT INTO late VALUES (1), (1)"))
        return "saved"

    monkeypatch.setattr("runback.api.app.PUBLIC_ROUTERS", [router])

    return TestClient(create_app(), raise_server_exceptions=False)


def test_an_expected_error_is_a_problem_and_saves_nothing(failing_client: TestClient, db: Session):
    response = failing_client.get("/api/missing")
    problem = response.json()

    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    assert set(problem) == {"type", "title", "status", "code", "detail", "correlation_id"}
    assert problem["code"] == "recording_not_found"
    assert problem["correlation_id"] == response.headers["X-Correlation-ID"]
    assert db.get(AppSetting, "half-done") is None


def test_an_unexpected_error_hides_its_text(failing_client: TestClient):
    response = failing_client.get("/api/crash")

    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"
    assert response.json()["correlation_id"]
    assert "internal text" not in response.text


def test_rejected_input_is_named_but_not_repeated(failing_client: TestClient):
    response = failing_client.post("/api/credentials", json={"password": "synthetic-pass"})

    assert response.status_code == 422
    assert "password" in response.json()["detail"]
    assert "synthetic-pass" not in response.text


def test_an_unknown_address_is_a_problem(failing_client: TestClient):
    assert failing_client.get("/api/nothing-here").json()["code"] == "not_found"


def test_handlers_see_the_correlation_id_of_their_request(failing_client: TestClient):
    response = failing_client.get("/api/correlation")

    assert response.json() == response.headers["X-Correlation-ID"]


def test_a_failing_commit_is_not_reported_as_saved(failing_client: TestClient, committed_database):
    assert failing_client.get("/api/failing-commit").status_code == 500


@pytest.mark.parametrize(("path", "status"), [("correlation", 200), ("crash", 500)])
def test_a_request_is_logged_without_its_query(failing_client: TestClient, caplog, path: str, status: int):
    with caplog.at_level(logging.INFO, logger="runback"):
        response = failing_client.get(f"/api/{path}?q=private-words")

    assert response.status_code == status
    assert f"GET '/api/{path}' {status}" in caplog.text
    assert "private-words" not in caplog.text
