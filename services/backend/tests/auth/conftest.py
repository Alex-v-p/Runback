from collections.abc import Callable
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from runback.core import clock
from runback.core.config import get_settings

SETUP_TOKEN = "test-setup-token-1234"
PASSWORD = "correct horse battery"


class Clock:
    def __init__(self) -> None:
        self.now = clock.now()

    def advance(self, **duration: float) -> None:
        self.now += timedelta(**duration)

    def read(self) -> datetime:
        return self.now


@pytest.fixture
def time(monkeypatch: pytest.MonkeyPatch) -> Clock:
    stopped = Clock()
    monkeypatch.setattr("runback.core.clock.now", stopped.read)

    return stopped


@pytest.fixture(autouse=True)
def setup_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RUNBACK_SETUP_TOKEN", SETUP_TOKEN)
    get_settings.cache_clear()


@pytest.fixture
def owner(client: TestClient, db: Session) -> None:
    """A set-up account, with `client` signed out."""
    response = client.post("/api/auth/setup", json={"setup_token": SETUP_TOKEN, "password": PASSWORD})

    assert response.status_code == 204
    client.cookies.clear()


@pytest.fixture
def sign_in(client: TestClient) -> Callable[..., TestClient]:
    def signed_in(password: str = PASSWORD) -> TestClient:
        browser = TestClient(client.app, base_url="https://runback.test")
        response = browser.post("/api/auth/sign-in", json={"password": password})

        assert response.status_code == 204
        browser.headers["X-CSRF-Token"] = browser.cookies["runback_csrf"]

        return browser

    return signed_in
