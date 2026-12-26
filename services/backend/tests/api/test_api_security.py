"""Default deny and CSRF, checked against every route of the app."""

import re
from collections.abc import Iterator
from datetime import timedelta

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy.orm import Session

from runback import features
from runback.api.app import create_app, openapi_document
from runback.api.security import CSRF_HEADER, SAFE_METHODS
from runback.auth.models import AuthSession
from runback.core import clock

# Everything that may answer without a session. Adding a line here is a security decision.
PUBLIC_ROUTES = {
    ("GET", "/api/health"),
    ("GET", "/api/auth/status"),
    ("POST", "/api/auth/setup"),
    ("POST", "/api/auth/sign-in"),
    ("POST", "/api/auth/reset-password"),
}


def all_routes(app: FastAPI) -> Iterator[tuple[str, str]]:
    for route in iter_route_contexts(app.routes):
        # A mounted app or a WebSocket has no methods and would escape this test.
        assert route.path is not None and route.methods, f"Unchecked kind of route: {route.route!r}"

        for method in route.methods:
            yield method, route.path


def test_the_walk_sees_every_documented_route():
    app = create_app()
    documented = {
        (method.upper(), path)
        for path, operations in openapi_document(app)["paths"].items()
        for method in operations
    }

    assert ("GET", "/api/app-info") in documented
    assert documented <= set(all_routes(app))


def test_every_route_that_is_not_listed_as_public_needs_a_session(client: TestClient):
    answers = {
        (method, path): client.request(
            method,
            re.sub(r"\{[^}]+\}", "x", path),
            headers={"Range": "bytes=0-1", "Content-Type": "application/json"},
            # Malformed: an answer about the body would show that it was read before the session check.
            content=None if method in SAFE_METHODS else b"{",
        )
        for method, path in all_routes(create_app())
        if (method, path) not in PUBLIC_ROUTES
    }

    assert answers
    assert {route: answer.status_code for route, answer in answers.items() if answer.status_code != 401} == {}


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json", "/api/docs", "/api/openapi.json"])
def test_the_interactive_docs_are_off(client: TestClient, path: str):
    assert client.get(path).status_code == 404


def test_an_unknown_token_is_refused(client: TestClient, db: Session):
    client.cookies.set("runback_session", "made-up")

    assert client.get("/api/app-info").status_code == 401


@pytest.mark.parametrize(
    "ended",
    [{"expires_at": clock.now() - timedelta(seconds=1)}, {"revoked_at": clock.now()}],
    ids=["expired", "revoked"],
)
def test_an_ended_session_is_refused(signed_in_client: TestClient, db: Session, ended: dict):
    db.query(AuthSession).update(ended)
    db.commit()

    response = signed_in_client.get("/api/app-info")

    assert response.status_code == 401
    assert response.json()["code"] == "not_signed_in"


class Change(BaseModel):
    title: str


@pytest.fixture
def changing_route(monkeypatch: pytest.MonkeyPatch) -> str:
    """A protected route that changes something. Requested before `client`, which builds the app."""
    router = APIRouter()

    @router.post("/test-change")
    def change_something() -> str:
        return "changed"

    monkeypatch.setattr("runback.api.app.ROUTERS", [*features.ROUTERS, router])

    @router.post("/test-body")
    def change_with_body(_body: Change) -> str:
        return "changed"

    return "/api/test-change"


def test_a_change_needs_the_csrf_token_of_this_session(changing_route: str, signed_in_client: TestClient):
    assert signed_in_client.post(changing_route).status_code == 200

    signed_in_client.headers[CSRF_HEADER] = "another-token"
    assert signed_in_client.post(changing_route).json()["code"] == "csrf_failed"

    del signed_in_client.headers[CSRF_HEADER]
    assert signed_in_client.post(changing_route).status_code == 403


def test_a_change_without_a_session_is_refused_before_the_csrf_check(changing_route: str, client: TestClient):
    assert client.post(changing_route).status_code == 401


def test_a_malformed_body_is_not_read_without_a_session(changing_route: str, client: TestClient):
    response = client.post("/api/test-body", content=b"{", headers={"Content-Type": "application/json"})

    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["correlation_id"] == response.headers["X-Correlation-ID"]


def test_a_malformed_body_is_not_read_without_the_csrf_token(
    changing_route: str, signed_in_client: TestClient
):
    malformed = {"content": b"{", "headers": {"Content-Type": "application/json"}}
    assert signed_in_client.post("/api/test-body", **malformed).status_code == 422

    del signed_in_client.headers[CSRF_HEADER]
    assert signed_in_client.post("/api/test-body", **malformed).json()["code"] == "csrf_failed"
