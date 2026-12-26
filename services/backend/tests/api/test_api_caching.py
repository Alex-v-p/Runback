"""Which answers a browser may not keep."""

import pytest
from fastapi import APIRouter, Response
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from runback import features
from runback.api.app import create_app


@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("/api/health", 200),
        ("/api/no-such-thing", 404),
        ("/api/app-info", 401),
    ],
)
def test_json_answers_are_not_kept(client: TestClient, db: Session, path: str, status: int):
    answer = client.get(path)

    assert answer.status_code == status
    assert answer.headers["Cache-Control"] == "no-store"


def test_a_signed_in_answer_and_a_refused_one_are_not_kept(signed_in_client: TestClient):
    answer = signed_in_client.get("/api/app-info")
    refused = signed_in_client.put("/api/preferences", json={})

    assert (answer.status_code, refused.status_code) == (200, 422)
    assert answer.headers["Cache-Control"] == "no-store"
    assert refused.headers["Cache-Control"] == "no-store"


def test_an_unexpected_error_is_not_kept(monkeypatch: pytest.MonkeyPatch):
    router = APIRouter()

    @router.get("/broken")
    def broken() -> None:
        raise RuntimeError("synthetic")

    monkeypatch.setattr("runback.api.app.PUBLIC_ROUTERS", [*features.PUBLIC_ROUTERS, router])
    answer = TestClient(create_app(), raise_server_exceptions=False).get("/api/broken")

    assert answer.status_code == 500
    assert answer.headers["Cache-Control"] == "no-store"


def test_files_keep_their_own_caching(monkeypatch: pytest.MonkeyPatch):
    router = APIRouter()

    @router.get("/picture")
    def picture() -> Response:
        return Response(b"x", media_type="image/webp", headers={"Cache-Control": "private, max-age=60"})

    @router.get("/bytes")
    def plain_bytes() -> Response:
        return Response(b"x", media_type="video/mp4")

    monkeypatch.setattr("runback.api.app.PUBLIC_ROUTERS", [*features.PUBLIC_ROUTERS, router])
    client = TestClient(create_app())

    assert client.get("/api/picture").headers["Cache-Control"] == "private, max-age=60"
    assert "Cache-Control" not in client.get("/api/bytes").headers
